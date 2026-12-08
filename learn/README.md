# Learn ML with your own Marketplace photos

This folder takes you from "a model someone else trained" to "a model I trained
on my own data, and I can measure whether it's better". Everything runs on a
normal laptop CPU. No GPU is needed.

You'll go through four steps:

1. **Use a ready-made model** (CLIP) to tag photos. This is *zero-shot*: it was never trained on your categories.
2. **Label** a few hundred of your own photos with `mpdeals label`.
3. **Train a linear probe**: a tiny model on top of CLIP. It takes about 10 seconds to train.
4. **Fine-tune a small network** (MobileNet) end to end. It takes 10 to 30 minutes on a CPU.

At each step you compare accuracy on the same held-out photos, so you can see
what each idea buys you.

---

## The ideas, in plain words

**Model.** A function with millions of adjustable numbers (*weights*). It turns
an input (a photo) into an output (scores for "bicycle", "sofa", and so on).

**Training.** Show the model examples where you know the answer (*labels*),
measure how wrong it is (*loss*), and nudge the weights to be a bit less wrong.
Repeat many times.

**Features / embeddings.** A pretrained model like CLIP turns any photo into a
list of 512 numbers that describe it. Photos of similar things get similar
lists. Much of modern ML is "get good features, then train something small on
top".

**Zero-shot.** CLIP was trained on hundreds of millions of image + caption pairs
from the internet. It can compare a photo with the text "a photo of a bicycle
for sale" without ever seeing your labels. That's what `tagger = "clip"` does.

**Linear probe.** Keep CLIP frozen. Use its 512 numbers as input to a very
simple classifier (logistic regression) that learns from *your* labels. It's
cheap, fast and surprisingly strong. `tagger = "probe"` uses the one you train.

**Fine-tuning.** Start from a network pretrained on ImageNet and keep training
*its* weights on your photos. It's more flexible, slower, and needs more data to
beat the probe.

**Train / validation split.** The model never learns from the *val* photos.
They're your honest exam. If you only measured on training photos, a model
that memorised them would look perfect and still be useless.

**Accuracy.** The share of val photos where the top guess matches your label.
Also look at the **confusions** (which categories get mixed up). They tell you
what to fix: more examples, clearer categories, or merging two that are
basically the same.

**Overfitting.** Training accuracy keeps rising while validation accuracy stalls
or drops. The model is memorising instead of learning. Fixes include more data,
*augmentation* (random crops and flips so it sees variety), fewer training steps,
or a simpler model.

---

## Setup (Windows, PowerShell)

From the project folder, with the virtual environment active
(`.\.venv\Scripts\Activate.ps1`):

```powershell
python -m pip install -e ".[learn]"
```

That installs PyTorch, OpenCLIP, scikit-learn and Pillow (about 1.5 GB). The
first CLIP run downloads the model weights once (about 600 MB).

The scripts are split into cells with `# %%`. In VS Code, open one and click
**Run Cell** to step through it like a notebook. Or just run the whole file:
`python learn/01_linear_probe.py`.

## Step 1: tag photos with CLIP

In `config.toml`:

```toml
[photos]
tagger = "clip"
```

Then run `mpdeals scan`. Each saved photo gets a tag, and you can filter by it in
the report. To tag photos you saved in earlier scans too, run `mpdeals tag`.

How it works: CLIP turns the photo into 512 numbers, and turns a sentence for each
category ("a photo of bicycle for sale.", "a close-up photo of bicycle.", ...) into
512 numbers too. The category whose sentences are closest wins. mpdeals averages six
phrasings per category (*prompt ensembling*), which is usually a little more accurate
than any one sentence. The probe script shows you the difference on your own photos.

## Step 2: label your photos

```powershell
mpdeals label
```

A page opens on your own computer. Press **Enter** when CLIP's guess is right,
or click the right category. Press **S** for photos that aren't useful (text
screenshots, blurry photos). Aim for **20+ photos per category** you care about;
50+ is better. Labelling 300 photos takes about 15 minutes.

Tips:
- Be consistent. If "armchair" and "sofa" are hard to tell apart, decide a rule or
  merge them in `[photos] labels`.
- Your labelled photos are also how you **measure** CLIP, so even if you stop
  here you learn how good it is on *your* photos:

```powershell
mpdeals evaluate         # CLIP's accuracy on your labels, per category, and its mix-ups
```

It also shows **coverage**: how often CLIP is sure enough (`min_confidence`) to tag
a photo at all, and how often those tags are right. Raising `min_confidence` makes
the tags it does give more trustworthy, but fewer photos get one. That trade-off
(precision against coverage) comes up everywhere in ML.

Then export the labels for training:

```powershell
mpdeals dataset          # writes dataset/train/<category>/... and dataset/val/...
```

## Step 3: linear probe (`01_linear_probe.py`)

```powershell
python learn/01_linear_probe.py
```

It prints three things:

1. **Zero-shot CLIP accuracy** on your val photos, with one sentence per category
   and with the six averaged. This is your baseline.
2. **Linear probe accuracy**, trained on your train photos.
3. A **learning curve**: accuracy when trained on 25%, 50% and 100% of your
   labels. If it's still climbing at 100%, more labels will help.

It saves `my_probe.npz`. To use it in the tool:

```toml
[photos]
tagger = "probe"
probe_path = "my_probe.npz"
```

`mpdeals evaluate` now measures your probe instead of CLIP. It only uses the
validation photos, because the probe learned from the others. If you gave
`mpdeals dataset` a different `--val`, pass the same one: `mpdeals evaluate --val 0.3`.

Things to try: change `C` (how strongly it's held back from overfitting), drop a
confusing category, or label 100 more photos, then run it again and compare.

## Step 4: fine-tune a small network (`02_finetune_small_model.py`)

```powershell
python learn/02_finetune_small_model.py
```

This starts from MobileNetV3-Small, a network trained on ImageNet that's small
enough for a CPU. It runs in two phases:

- **Phase A**: freeze everything except the last layer and train only that. This is
  similar in spirit to the probe.
- **Phase B**: unfreeze the last few blocks with a smaller learning rate, so the
  network adapts its features to Marketplace photos.

Watch train and val accuracy each epoch. When they drift apart, that's
overfitting. With a few hundred photos, don't be surprised if the CLIP probe
still wins. CLIP has seen far more images. Fine-tuning usually pulls ahead
with more data, or when your categories are unusual.

## Where to go next

- Swap MobileNet for `resnet18` or `efficientnet_b0` and compare.
- Try a bigger CLIP (`ViT-B-16`) in the probe script: it's slower but often more accurate.
- Add "condition" labels (new / used / broken) and train a second classifier.
- Read: the [fast.ai course](https://course.fast.ai) (practical, free) and the
  [CLIP paper](https://arxiv.org/abs/2103.00020) (section 3 covers zero-shot and linear probes).
