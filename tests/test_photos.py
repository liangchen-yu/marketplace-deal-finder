import pytest

from mpdeals.parse import Listing
from mpdeals.photos import PhotoConfig, tag_listings
from mpdeals.score import score_all
from mpdeals.store import Store


def L(i, title, price, tags=(), image_file=""):
    return Listing(
        id=str(i),
        url="",
        title=title,
        price=price,
        search="s",
        photo_tags=list(tags),
        image_file=image_file,
    )


def test_photo_shows_filters_out_other_things():
    got = {
        s.listing.id: s
        for s in score_all(
            [L(1, "For sale", 0, ["bicycle"]), L(2, "For sale", 0, ["sofa"]), L(3, "For sale", 0)],
            photo_shows={"s": ["bicycle"]},
        )
    }
    assert got["1"].score >= 35
    assert got["2"].score < 0 and any("not bicycle" in r for r in got["2"].reasons)
    assert any("not checked" in r for r in got["3"].reasons)


def test_vague_title_compared_by_photo():
    pool = [L(i, f"Trek {i}", 300 + i, ["bicycle"]) for i in range(5)]
    vague = L(99, "Selling as pictured", 60, ["bicycle"])
    s = {x.listing.id: x for x in score_all(pool + [vague])}["99"]
    assert any('photos also show "bicycle"' in r for r in s.reasons)


class FakeTagger:
    labels = ["bicycle", "sofa", "lamp"]

    def __init__(self):
        self.calls = 0
        self.batches = []

    def rank_batch(self, photos):
        self.batches.append(len(photos))
        out = []
        for data in photos:
            self.calls += 1
            if b"broken" in data:
                out.append(None)
            elif b"bike" in data:
                out.append([("bicycle", 0.9), ("lamp", 0.06), ("sofa", 0.04)])
            else:
                out.append([("sofa", 0.8), ("lamp", 0.15), ("bicycle", 0.05)])
        return out


def test_tagging_uses_saved_photos_and_cache(tmp_path):
    (tmp_path / "1.jpg").write_bytes(b"bike photo")
    (tmp_path / "2.jpg").write_bytes(b"couch photo")
    listings = [
        L(1, "x", 10, image_file=str(tmp_path / "1.jpg")),
        L(2, "y", 10, image_file=str(tmp_path / "2.jpg")),
        L(3, "no photo", 10),
        L(4, "demo", 10, ["books"]),
    ]
    cfg = PhotoConfig(tagger="clip")
    store = Store(tmp_path / "h.sqlite")
    fake = FakeTagger()
    tags = tag_listings(listings, cfg, store, tagger=fake)
    assert tags == {"1": ["bicycle"], "2": ["sofa"], "4": ["books"]}
    assert fake.calls == 2
    tag_listings(listings, cfg, store, tagger=fake)
    assert fake.calls == 2  # second run comes from the cache


def test_tagger_none_does_nothing():
    assert tag_listings([L(1, "x", 1)], PhotoConfig()) == {}


def test_label_export_builds_imagefolder_dataset(tmp_path):
    from mpdeals.labeling import SKIP, export, split_of

    images = tmp_path / "images"
    images.mkdir()
    store = Store(tmp_path / "h.sqlite")
    store.update([L(i, f"t{i}", 1) for i in range(40)])
    for i in range(40):
        (images / f"{i}.jpg").write_bytes(b"\xff\xd8x")
        store.save_label(str(i), SKIP if i == 0 else ("bicycle" if i % 2 else "sofa"), "sofa")
    counts = export(store, images, tmp_path / "ds", val_share=0.25)
    assert sum(counts.values()) == 39  # the skipped photo is left out
    assert counts[("val", "bicycle")] + counts[("val", "sofa")] > 0
    assert (
        (tmp_path / "ds" / "labels.csv")
        .read_text(encoding="utf-8")
        .startswith("id,label,tagger_guess,split")
    )
    assert split_of("123", 0.2) == split_of("123", 0.2)  # stable between runs


def test_top_tags_respects_limits():
    from mpdeals.photos import top_tags

    ranking = [("bicycle", 0.6), ("lamp", 0.3), ("sofa", 0.1)]
    assert top_tags(ranking, PhotoConfig(max_tags=2, min_confidence=0.25)) == ["bicycle", "lamp"]
    assert top_tags(ranking, PhotoConfig(max_tags=1, min_confidence=0.25)) == ["bicycle"]
    assert top_tags(ranking, PhotoConfig(max_tags=2, min_confidence=0.7)) == []


def test_tagging_batches_skips_unreadable_and_caps(tmp_path, monkeypatch):
    import mpdeals.photos as ph

    monkeypatch.setattr(ph, "BATCH", 4)
    listings = []
    for i in range(10):
        f = tmp_path / f"{i}.jpg"
        f.write_bytes(b"broken" if i == 3 else f"bike {i}".encode())
        listings.append(L(i, "x", 1, image_file=str(f)))
    store = Store(tmp_path / "h.sqlite")
    fake = FakeTagger()
    tags = tag_listings(listings, PhotoConfig(tagger="clip", max_photos=9), store, tagger=fake)
    assert fake.batches == [4, 4, 1]  # 9 photos (max_photos) in batches of 4
    assert "3" not in tags and "9" not in tags  # unreadable photo; over the cap
    assert tags["0"] == ["bicycle"]
    fake2 = FakeTagger()
    tags = tag_listings(listings, PhotoConfig(tagger="clip"), store, tagger=fake2)
    assert fake2.calls == 2  # only the unreadable one and the one over the cap are retried


def test_changing_prompts_or_labels_retags(tmp_path, monkeypatch):
    import mpdeals.photos as ph

    (tmp_path / "1.jpg").write_bytes(b"bike")
    listing = [L(1, "x", 1, image_file=str(tmp_path / "1.jpg"))]
    store = Store(tmp_path / "h.sqlite")
    fake = FakeTagger()
    tag_listings(listing, PhotoConfig(tagger="clip"), store, tagger=fake)
    tag_listings(listing, PhotoConfig(tagger="clip"), store, tagger=fake)
    assert fake.calls == 1
    tag_listings(listing, PhotoConfig(tagger="clip", labels=["bicycle", "sofa"]), store, fake)
    assert fake.calls == 2
    monkeypatch.setattr(ph, "TEMPLATES", ["a picture of {}."])
    tag_listings(listing, PhotoConfig(tagger="clip"), store, tagger=fake)
    assert fake.calls == 3


def test_prompt_ensemble_averages_each_labels_sentences():
    torch = pytest.importorskip("torch")
    from mpdeals.photos import text_features

    class Model:  # each sentence becomes a vector that depends on its words
        def encode_text(self, tokens):
            return torch.stack([torch.tensor([len(t), t.count("o") + 1.0, 1.0]) for t in tokens])

    t = text_features(Model(), lambda prompts: prompts, ["sofa", "lamp"], ["{}", "a photo of {}"])
    assert t.shape == (2, 3)
    assert torch.allclose(t.norm(dim=-1), torch.ones(2))
    assert not torch.allclose(t[0], t[1])


def test_clip_tagger_end_to_end_with_random_weights():
    pytest.importorskip("open_clip")
    import io

    from PIL import Image

    from mpdeals.photos import ClipTagger

    class Untrained(ClipTagger):
        PRETRAINED = ""  # no download: checks the plumbing, not the accuracy

    tagger = Untrained(PhotoConfig(tagger="clip", labels=["bicycle", "sofa", "lamp"]))
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), (200, 30, 30)).save(buf, "JPEG")
    good = buf.getvalue()
    out = tagger.rank_batch([good, b"not a photo", good])
    assert out[1] is None
    assert [lbl for lbl, _ in out[0]] == [lbl for lbl, _ in out[2]]
    assert sorted(lbl for lbl, _ in out[0]) == ["bicycle", "lamp", "sofa"]
    assert abs(sum(p for _, p in out[0]) - 1) < 0.01
