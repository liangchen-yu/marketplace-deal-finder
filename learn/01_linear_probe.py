"""Step 3: zero-shot CLIP vs. a linear probe trained on your own labels.

Run the whole file:   python learn/01_linear_probe.py
Or step through it:   open in VS Code and click "Run Cell" above each # %% line.

Needs:  python -m pip install -e ".[learn]"   and a dataset from `mpdeals dataset`.
"""

# %% Settings: change these and re-run to experiment
import os
from pathlib import Path

DATA = Path(os.environ.get("MPDEALS_DATASET", "dataset"))  # from `mpdeals dataset`
CLIP_MODEL = "ViT-B-32"  # try "ViT-B-16" later: slower, often more accurate
CLIP_PRETRAINED = os.environ.get("MPDEALS_CLIP_WEIGHTS", "laion2b_s34b_b79k")
C = 1.0  # smaller = simpler model (less overfitting), bigger = fits training data harder
OUT = Path("my_probe.npz")

# %% Load the dataset: a list of (photo path, label) for train and val
from collections import Counter


def load_split(split: str) -> list[tuple[Path, str]]:
    folder = DATA / split
    return sorted((p, p.parent.name) for p in folder.glob("*/*.jpg"))


train, val = load_split("train"), load_split("val")
labels = sorted({lbl for _, lbl in train})
val = [(p, lbl) for p, lbl in val if lbl in labels]  # can't predict a class never trained on
print(f"{len(train)} training photos, {len(val)} validation photos, {len(labels)} categories")
for lbl, n in sorted(Counter(lbl for _, lbl in train).items()):
    print(f"  {lbl:<24}{n:>4}")
if len(train) < 10 or not val:
    raise SystemExit("Too few labels. Label more with `mpdeals label`, then `mpdeals dataset`.")

# %% Turn every photo into 512 numbers with CLIP (the "features")
import numpy as np
import open_clip
import torch
from PIL import Image

torch.set_num_threads(os.cpu_count() or 4)
model, _, preprocess = open_clip.create_model_and_transforms(
    CLIP_MODEL, pretrained=CLIP_PRETRAINED or None
)
model.eval()
tokenizer = open_clip.get_tokenizer(CLIP_MODEL)


def features(items: list[tuple[Path, str]], batch: int = 32) -> np.ndarray:
    out = []
    for i in range(0, len(items), batch):
        imgs = torch.stack(
            [preprocess(Image.open(p).convert("RGB")) for p, _ in items[i : i + batch]]
        )
        with torch.no_grad():
            f = model.encode_image(imgs)
        out.append((f / f.norm(dim=-1, keepdim=True)).numpy())
        print(f"  embedded {min(i + batch, len(items))}/{len(items)}", end="\r")
    print()
    return np.concatenate(out)


X_train, X_val = features(train), features(val)
y_train = np.array([labels.index(lbl) for _, lbl in train])
y_val = np.array([labels.index(lbl) for _, lbl in val])
print("Each photo is now a vector of", X_train.shape[1], "numbers.")

# %% Baseline: zero-shot CLIP (no training on your labels at all)
# CLIP turns a sentence per category into 512 numbers too; the photo's guess is the
# category whose sentence is closest. mpdeals averages several phrasings per category
# ("prompt ensembling"); here you can see whether that beats a single sentence.
from mpdeals.photos import TEMPLATES, text_features


def zero_shot_accuracy(templates: list[str]) -> float:
    text = text_features(model, tokenizer, labels, templates).numpy()
    return ((X_val @ text.T).argmax(axis=1) == y_val).mean()


single = zero_shot_accuracy(["a photo of {} for sale."])
zero_shot_acc = zero_shot_accuracy(TEMPLATES)  # what `tagger = "clip"` does
print(
    f"Zero-shot CLIP accuracy on val: one sentence {single:.0%}, "
    f"{len(TEMPLATES)} sentences averaged {zero_shot_acc:.0%}"
)

# %% Linear probe: logistic regression on CLIP features, trained on YOUR labels
from sklearn.linear_model import LogisticRegression

probe = LogisticRegression(C=C, max_iter=5000)
probe.fit(X_train, y_train)
train_acc = probe.score(X_train, y_train)
probe_acc = probe.score(X_val, y_val)
print(f"Linear probe accuracy: train {train_acc:.0%}, val {probe_acc:.0%}")
print("(A big gap between train and val means overfitting: try a smaller C or more labels.)")

# %% Where does it go wrong? Confusions on the val photos
pred = probe.predict(X_val)
mistakes = Counter((labels[a], labels[b]) for a, b in zip(y_val, pred, strict=True) if a != b)
print("Most common mix-ups (true -> predicted):")
for (truth, guess), n in mistakes.most_common(8):
    print(f"  {truth:>20} -> {guess:<20} x{n}")
print("\nPer-category val accuracy:")
for i, lbl in enumerate(labels):
    mask = y_val == i
    if mask.any():
        print(f"  {lbl:<24}{(pred[mask] == i).mean():>6.0%}  ({mask.sum()} photos)")

# %% Learning curve: would more labels help?
rng = np.random.default_rng(0)
print("Training on part of your labels:")
for share in (0.25, 0.5, 1.0):
    n = max(len(labels), int(len(X_train) * share))
    idx = rng.permutation(len(X_train))[:n]
    if len(set(y_train[idx])) < 2:
        continue
    m = LogisticRegression(C=C, max_iter=5000).fit(X_train[idx], y_train[idx])
    print(f"  {share:>4.0%} of labels ({n:>4} photos): val accuracy {m.score(X_val, y_val):.0%}")
print("Still rising at 100%? Then labelling more photos is the best next step.")

# %% Save the probe so `tagger = "probe"` in config.toml can use it
# Logistic regression is just: scores = features @ W.T + b, then softmax.
W, b = probe.coef_, probe.intercept_
if len(labels) == 2:  # sklearn stores 2-class models as one row; expand to two
    W, b = np.vstack([-W, W]) / 2, np.array([-b[0], b[0]]) / 2
np.savez(
    OUT, W=W, b=b, labels=np.array(labels), clip_model=CLIP_MODEL, clip_pretrained=CLIP_PRETRAINED
)
print(f'Saved {OUT}. Set [photos] tagger = "probe" in config.toml to use it.')
print(f"\nSummary: zero-shot {zero_shot_acc:.0%}  ->  your probe {probe_acc:.0%}")
