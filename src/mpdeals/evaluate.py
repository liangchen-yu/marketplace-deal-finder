"""How good is the photo tagger? Compare its guesses with the labels you gave.

`mpdeals evaluate` runs your [photos] tagger on every photo you labelled with
`mpdeals label` and prints:

- accuracy: how often its best guess matches your label
- top-2 accuracy: how often your label is in its two best guesses
- coverage: how often it is sure enough to tag at all (min_confidence), and how
  often those confident tags are right. Raising min_confidence trades coverage
  for being right more often.
- per category, and the most common mix-ups

For "probe" (a model you trained on your labels) only the validation photos
count: testing a model on photos it learned from flatters it.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field


@dataclass
class Result:
    total: int = 0  # photos tested
    right: int = 0  # best guess matched your label
    right_top2: int = 0
    confident: int = 0  # best guess was at least min_confidence
    confident_right: int = 0
    unreadable: int = 0  # the tagger couldn't read the photo
    per_label: Counter = field(default_factory=Counter)  # your label -> photos
    per_label_right: Counter = field(default_factory=Counter)
    mixups: Counter = field(default_factory=Counter)  # (your label, its guess) -> photos
    unknown: Counter = field(default_factory=Counter)  # your labels the tagger doesn't know


def score(
    pairs: list[tuple[str, list[tuple[str, float]] | None]],
    known_labels: list[str],
    min_confidence: float,
) -> Result:
    """pairs: (your label, the tagger's ranking best first, or None if it failed)."""
    r = Result()
    known = set(known_labels)
    for truth, ranking in pairs:
        if truth not in known:
            r.unknown[truth] += 1
            continue
        if ranking is None:
            r.unreadable += 1
            continue
        r.total += 1
        r.per_label[truth] += 1
        guess, p = ranking[0] if ranking else ("(nothing)", 0.0)
        top2 = [lbl for lbl, _ in ranking[:2]]
        if guess == truth:
            r.right += 1
            r.per_label_right[truth] += 1
        else:
            r.mixups[(truth, guess)] += 1
        if truth in top2:
            r.right_top2 += 1
        if p >= min_confidence:
            r.confident += 1
            r.confident_right += int(guess == truth)
    return r


def _pct(a: int, b: int) -> str:
    return f"{a / b:.0%}" if b else "-"


def format_result(r: Result, title: str, min_confidence: float) -> str:
    lines = [title, ""]
    if not r.total:
        lines.append("No photos to test.")
    else:
        lines += [
            f"Accuracy        {_pct(r.right, r.total):>5}  ({r.right} of {r.total} photos)",
            f"Top-2 accuracy  {_pct(r.right_top2, r.total):>5}  (your label in its 2 best guesses)",
            f"Confident       {_pct(r.confident, r.total):>5}  (best guess at least "
            f"{min_confidence:.2f}, so it gets tagged)",
            f"  ...and right  {_pct(r.confident_right, r.confident):>5}  of those",
            "",
            f"{'your label':<24}{'right':>7}{'photos':>8}",
        ]
        for lbl, n in sorted(r.per_label.items(), key=lambda x: (-x[1], x[0])):
            flag = "   <- few photos, rough number" if n < 5 else ""
            lines.append(f"{lbl:<24}{_pct(r.per_label_right[lbl], n):>7}{n:>8}{flag}")
        if r.mixups:
            lines += ["", "Most common mix-ups (your label -> its guess):"]
            for (truth, guess), n in r.mixups.most_common(8):
                lines.append(f"  {truth:>22} -> {guess:<22} x{n}")
    if r.unreadable:
        lines += ["", f"{r.unreadable} photos couldn't be read and were left out."]
    if r.unknown:
        names = ", ".join(f"{k} ({v})" for k, v in r.unknown.most_common())
        lines += ["", f"Left out, the tagger doesn't know these labels: {names}"]
    return "\n".join(lines)
