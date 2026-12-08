import pytest

from mpdeals.cli import main
from mpdeals.evaluate import format_result, score
from mpdeals.parse import Listing
from mpdeals.store import Store

BIKE = [("bicycle", 0.9), ("sofa", 0.06), ("lamp", 0.04)]
UNSURE = [("lamp", 0.4), ("sofa", 0.35), ("bicycle", 0.25)]


def test_score_counts_right_top2_and_confidence():
    pairs = [
        ("bicycle", BIKE),  # right, confident
        ("sofa", BIKE),  # wrong, sofa is 2nd
        ("bicycle", UNSURE),  # wrong, not in top 2, not confident
        ("lamp", None),  # tagger couldn't read the photo
        ("rug", BIKE),  # a label the tagger doesn't know
    ]
    r = score(pairs, ["bicycle", "sofa", "lamp"], min_confidence=0.5)
    assert (r.total, r.right, r.right_top2) == (3, 1, 2)
    assert (r.confident, r.confident_right) == (2, 1)
    assert r.unreadable == 1 and r.unknown == {"rug": 1}
    assert r.mixups[("sofa", "bicycle")] == 1
    text = format_result(r, "Test", 0.5)
    assert "Accuracy" in text and "33%" in text and "sofa" in text
    assert "doesn't know these labels: rug (1)" in text
    assert "couldn't be read" in text


def test_score_handles_empty_ranking_and_nothing_to_test():
    r = score([("sofa", [])], ["sofa"], 0.25)
    assert r.total == 1 and r.right == 0 and r.mixups[("sofa", "(nothing)")] == 1
    assert "No photos to test" in format_result(score([], ["sofa"], 0.25), "T", 0.25)


class FakeTagger:
    labels = ["bicycle", "sofa", "lamp"]

    def __init__(self):
        self.seen = []

    def rank_batch(self, photos):
        self.seen += photos
        return [
            BIKE if b"bike" in p else [("sofa", 0.7), ("lamp", 0.2), ("bicycle", 0.1)]
            for p in photos
        ]


@pytest.fixture
def labelled(tmp_path):
    """A data folder with 30 labelled photos: 20 bikes, 10 sofas."""
    data = tmp_path / "data"
    (data / "images").mkdir(parents=True)
    store = Store(data / "history.sqlite")
    store.update([Listing(id=str(i), url="", title=f"t{i}", price=1) for i in range(31)])
    for i in range(30):
        kind = "bike" if i < 20 else "sofa"
        (data / "images" / f"{i}.jpg").write_bytes(kind.encode())
        store.save_label(str(i), "bicycle" if kind == "bike" else "sofa")
    store.save_label("30", "_skip")  # "not a useful photo": never tested
    (data / "images" / "30.jpg").write_bytes(b"screenshot")

    def config(tagger):
        cfg = tmp_path / f"{tagger}.toml"
        cfg.write_text(
            f'data_dir = "{data.as_posix()}"\n[photos]\ntagger = "{tagger}"\n'
            '[[search]]\nname = "x"\nlocation = "dublin"\n',
            encoding="utf-8",
        )
        return str(cfg)

    return config


def test_evaluate_command(labelled, monkeypatch, capsys):
    import mpdeals.photos as ph

    fake = FakeTagger()
    monkeypatch.setattr(ph, "make_tagger", lambda cfg: fake)
    main(["evaluate", "-c", labelled("clip")])
    out = capsys.readouterr().out
    assert len(fake.seen) == 30  # every labelled photo except the skipped one
    assert "100%  (30 of 30 photos)" in out


def test_evaluate_probe_uses_validation_photos_only(labelled, monkeypatch, capsys):
    import mpdeals.photos as ph
    from mpdeals.labeling import split_of

    fake = FakeTagger()
    monkeypatch.setattr(ph, "make_tagger", lambda cfg: fake)
    main(["evaluate", "-c", labelled("probe"), "--val", "0.5"])
    expected = sum(split_of(str(i), 0.5) == "val" for i in range(30))
    assert 0 < len(fake.seen) == expected < 30
    assert "validation photos" in capsys.readouterr().out


def test_paid_tagger_needs_yes(labelled, monkeypatch):
    import mpdeals.photos as ph

    monkeypatch.setattr(ph, "make_tagger", lambda cfg: pytest.fail("must not start"))
    for argv in (["evaluate", "-c", labelled("claude")], ["tag", "-c", labelled("claude")]):
        with pytest.raises(SystemExit, match="--yes"):
            main(argv)


def test_tag_command_fills_label_page_guesses(labelled, monkeypatch, capsys):
    import mpdeals.photos as ph

    monkeypatch.setattr(ph, "make_tagger", lambda cfg: FakeTagger())
    main(["tag", "-c", labelled("clip")])
    out = capsys.readouterr().out
    assert "31 of 31 saved photos tagged" in out
    assert "bicycle" in out and "sofa" in out


def test_no_tagger_chosen(labelled):
    with pytest.raises(SystemExit, match="No photo tagger"):
        main(["evaluate", "-c", labelled("none")])
