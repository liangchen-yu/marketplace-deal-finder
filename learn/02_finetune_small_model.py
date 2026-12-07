"""Step 4: fine-tune a small pretrained network (MobileNetV3-Small) on your photos.

Run the whole file:   python learn/02_finetune_small_model.py
Or step through it:   open in VS Code and click "Run Cell" above each # %% line.

On a laptop CPU, expect roughly 1-3 minutes per epoch for a few hundred photos.
"""

# %% Settings
import os
import time
from pathlib import Path

DATA = Path(os.environ.get("MPDEALS_DATASET", "dataset"))
EPOCHS_HEAD = 5  # phase A: train only the new last layer
EPOCHS_FINETUNE = 3  # phase B: also adapt the last blocks of the network
BATCH = 32
LR_HEAD, LR_FINETUNE = 1e-3, 1e-4  # learning rate: how big each nudge to the weights is
PRETRAINED = os.environ.get("MPDEALS_PRETRAINED", "1") == "1"  # 0 = start from random weights
OUT = Path("my_mobilenet.pt")

# %% Data: ImageFolder reads dataset/train/<label>/*.jpg; augmentation adds variety
import torch
from torch import nn
from torchvision import datasets, models, transforms

torch.set_num_threads(os.cpu_count() or 4)
torch.manual_seed(0)
norm = transforms.Normalize([0.485, 0.456, 0.406], [0.229, 0.224, 0.225])  # ImageNet stats
train_tf = transforms.Compose(
    [
        transforms.RandomResizedCrop(224, scale=(0.6, 1.0)),  # random zoom/crop
        transforms.RandomHorizontalFlip(),  # a mirrored sofa is still a sofa
        transforms.ColorJitter(0.2, 0.2, 0.2),  # different lighting
        transforms.ToTensor(),
        norm,
    ]
)
val_tf = transforms.Compose(
    [
        transforms.Resize(256),
        transforms.CenterCrop(224),
        transforms.ToTensor(),
        norm,
    ]
)
train_ds = datasets.ImageFolder(DATA / "train", train_tf)
val_ds = datasets.ImageFolder(DATA / "val", val_tf)
labels = train_ds.classes
if val_ds.classes != labels:
    # Make val use the same label numbers as train; drop classes train never saw.
    keep = {i: labels.index(c) for i, c in enumerate(val_ds.classes) if c in labels}
    val_ds.samples = [(p, keep[y]) for p, y in val_ds.samples if y in keep]
    val_ds.targets = [y for _, y in val_ds.samples]
train_dl = torch.utils.data.DataLoader(train_ds, BATCH, shuffle=True)
val_dl = torch.utils.data.DataLoader(val_ds, BATCH)
print(f"{len(train_ds)} train / {len(val_ds)} val photos, {len(labels)} categories: {labels}")

# %% Model: MobileNetV3-Small pretrained on ImageNet, with a new last layer for our labels
weights = models.MobileNet_V3_Small_Weights.DEFAULT if PRETRAINED else None
net = models.mobilenet_v3_small(weights=weights)
net.classifier[-1] = nn.Linear(net.classifier[-1].in_features, len(labels))
print(f"{sum(p.numel() for p in net.parameters()):,} weights in total")


def accuracy(dl) -> float:
    net.eval()
    right = total = 0
    with torch.no_grad():
        for x, y in dl:
            right += (net(x).argmax(1) == y).sum().item()
            total += len(y)
    return right / max(total, 1)


def train(epochs: int, lr: float, phase: str) -> None:
    params = [p for p in net.parameters() if p.requires_grad]
    opt = torch.optim.AdamW(params, lr=lr)
    loss_fn = nn.CrossEntropyLoss()
    for epoch in range(1, epochs + 1):
        net.train()
        start, losses = time.time(), []
        for x, y in train_dl:
            opt.zero_grad()
            loss = loss_fn(net(x), y)  # how wrong are we on this batch?
            loss.backward()  # which way should each weight move?
            opt.step()  # move them a little
            losses.append(loss.item())
        print(
            f"[{phase}] epoch {epoch}/{epochs}  loss {sum(losses) / len(losses):.3f}  "
            f"train acc {accuracy(train_dl):.0%}  val acc {accuracy(val_dl):.0%}  "
            f"({time.time() - start:.0f}s)"
        )


# %% Phase A: freeze the pretrained part, train only the new last layer
for p in net.parameters():
    p.requires_grad = False
for p in net.classifier.parameters():
    p.requires_grad = True
train(EPOCHS_HEAD, LR_HEAD, "head only")

# %% Phase B: also unfreeze the last few feature blocks, with a smaller learning rate
for p in net.features[-3:].parameters():
    p.requires_grad = True
train(EPOCHS_FINETUNE, LR_FINETUNE, "fine-tune")

# %% Result
final = accuracy(val_dl)
torch.save({"state_dict": net.state_dict(), "labels": labels}, OUT)
print(f"\nFine-tuned MobileNet val accuracy: {final:.0%}  (saved {OUT})")
print("Compare with the zero-shot and probe numbers from 01_linear_probe.py.")
