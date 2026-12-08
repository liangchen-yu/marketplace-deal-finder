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
    def __init__(self):
        self.calls = 0

    def tag(self, data):
        self.calls += 1
        return [("bicycle", 0.9)] if b"bike" in data else [("sofa", 0.8)]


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
    from mpdeals.labeling import SKIP, _split, export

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
    assert _split("123", 0.2) == _split("123", 0.2)  # stable between runs
