"""Tag each listing with what its photo shows, for sellers who don't name the item
or pick a category ("for sale", "as pictured", "€20").

Three optional taggers, chosen with `[photos] tagger` in config.toml:

- "clip": a free model that runs on your own computer (OpenCLIP ViT-B-32).
  Install with `python -m pip install -e ".[photos]"` (about 1.5 GB with PyTorch;
  the model downloads once on first use, about 600 MB). Roughly 0.1-0.3 s per photo
  on a laptop CPU. Photos never leave your computer. Good at broad things (bike,
  sofa, phone), weaker at fine detail (exact model, condition).
- "probe": your own small model on top of CLIP, trained on your labels with
  learn/01_linear_probe.py. Same install and speed as "clip".
- "claude": Anthropic's Claude vision API. Install with
  `python -m pip install -e ".[claude]"` and log in with `ant auth login` or set
  ANTHROPIC_API_KEY. More accurate, costs money per photo (see README), and sends
  each photo to Anthropic.

Every tagger ranks the labels for a batch of photos (`rank_batch`); the top ones
above min_confidence become the listing's tags. Tags are cached in the history
database, so each photo is only tagged once.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
from dataclasses import dataclass, field
from pathlib import Path

from .parse import Listing

DEFAULT_LABELS = [
    "bicycle",
    "sofa",
    "armchair",
    "table",
    "chair",
    "bed",
    "wardrobe",
    "desk",
    "mobile phone",
    "laptop",
    "tablet",
    "television",
    "games console",
    "camera",
    "headphones",
    "speaker",
    "kitchen appliance",
    "washing machine",
    "fridge",
    "power tool",
    "garden tool",
    "lawn mower",
    "clothes",
    "shoes",
    "handbag",
    "jewellery or watch",
    "toys",
    "baby gear",
    "books",
    "musical instrument",
    "sports equipment",
    "car",
    "motorbike",
    "car parts",
    "lamp",
    "rug",
    "mirror",
    "plant",
    "building materials",
    "artwork",
    "boxes",
    "other",
]


@dataclass
class PhotoConfig:
    tagger: str = "none"  # "none", "clip", "probe" or "claude"
    probe_path: str = "my_probe.npz"  # probe only: the model you trained (learn/01_...)
    labels: list[str] = field(default_factory=lambda: list(DEFAULT_LABELS))
    min_confidence: float = 0.25  # clip only: drop weaker guesses
    max_tags: int = 2
    claude_model: str = "claude-opus-5-5"
    max_photos: int = 300  # per scan, to bound time and cost


def _image_bytes(listing: Listing) -> bytes | None:
    if listing.image_file:
        try:
            return Path(listing.image_file).read_bytes()
        except OSError:
            return None
    if listing.image.startswith("data:image/") and ";base64," in listing.image:
        if listing.image.startswith("data:image/svg"):
            return None  # drawings (demo data) can't be read as photos
        return base64.b64decode(listing.image.split(",", 1)[1])
    return None  # only saved photos are tagged: no extra requests to Facebook


def _small_jpeg(data: bytes, size: int = 384) -> bytes:
    """Shrink before sending/encoding: faster, and fewer image tokens for the API."""
    from PIL import Image

    img = Image.open(io.BytesIO(data)).convert("RGB")
    img.thumbnail((size, size))
    out = io.BytesIO()
    img.save(out, "JPEG", quality=85)
    return out.getvalue()


# CLIP compares a photo with a sentence per category. Several phrasings per category,
# averaged ("prompt ensembling"), give steadier guesses than any single sentence.
# No "a"/"an": some labels are plural ("clothes", "toys").
TEMPLATES = [
    "a photo of {} for sale.",
    "a photo of {}.",
    "a phone photo of {} at home.",
    "a close-up photo of {}.",
    "used {} for sale.",
    "{} in a marketplace listing.",
]
BATCH = 16  # photos per model call: faster than one at a time, still light on memory


def text_features(model, tokenizer, labels: list[str], templates: list[str] = TEMPLATES):
    """One unit-length vector per label: the average of its sentences' CLIP vectors."""
    import torch

    prompts = [t.format(lbl) for lbl in labels for t in templates]
    with torch.no_grad():
        t = model.encode_text(tokenizer(prompts)).float()
    t = t / t.norm(dim=-1, keepdim=True)
    t = t.reshape(len(labels), len(templates), -1).mean(dim=1)
    return t / t.norm(dim=-1, keepdim=True)


def top_tags(ranking: list[tuple[str, float]], cfg: PhotoConfig) -> list[str]:
    """The tags worth keeping: at most max_tags, each at least min_confidence."""
    return [lbl for lbl, p in ranking[: cfg.max_tags] if p >= cfg.min_confidence]


class ClipTagger:
    MODEL, PRETRAINED = "ViT-B-32", "laion2b_s34b_b79k"

    def __init__(self, cfg: PhotoConfig):
        try:
            import open_clip
            import torch
        except ImportError as e:
            raise SystemExit(
                "The local photo tagger isn't installed. Run:\n"
                '  python -m pip install -e ".[photos]"'
            ) from e
        self.torch = torch
        self.cfg = cfg
        self.labels = list(cfg.labels)
        print("Loading the local photo model (first time downloads ~600 MB)...")
        self.model, _, self.preprocess = open_clip.create_model_and_transforms(
            self.MODEL, pretrained=self.PRETRAINED or None
        )
        self.model.eval()
        self.text = text_features(self.model, open_clip.get_tokenizer(self.MODEL), self.labels)

    def features(self, photos: list[bytes]) -> list:
        """CLIP's vector for each photo (None for a photo that can't be opened)."""
        from PIL import Image

        imgs, ok = [], []
        for i, data in enumerate(photos):
            try:
                imgs.append(self.preprocess(Image.open(io.BytesIO(data)).convert("RGB")))
                ok.append(i)
            except Exception as e:  # truncated download, not an image...
                print(f"  couldn't open a photo: {e}")
        out: list = [None] * len(photos)
        if imgs:
            with self.torch.no_grad():
                f = self.model.encode_image(self.torch.stack(imgs)).float()
            f = f / f.norm(dim=-1, keepdim=True)
            for j, i in enumerate(ok):
                out[i] = f[j]
        return out

    def probabilities(self, f) -> list[float]:
        """How likely each label is for one photo's vector (they add up to 1)."""
        return (100.0 * f @ self.text.T).softmax(dim=-1).tolist()

    def rank_batch(self, photos: list[bytes]) -> list[list[tuple[str, float]] | None]:
        """For each photo, every label with its probability, best first."""
        out: list[list[tuple[str, float]] | None] = []
        for f in self.features(photos):
            if f is None:
                out.append(None)
                continue
            probs = zip(self.labels, self.probabilities(f), strict=True)
            out.append([(lbl, round(p, 3)) for lbl, p in sorted(probs, key=lambda x: -x[1])])
        return out


class ProbeTagger(ClipTagger):
    """Your own model: CLIP turns the photo into numbers (features), and a small
    classifier you trained in learn/01_linear_probe.py turns those into a category."""

    def __init__(self, cfg: PhotoConfig):
        import numpy as np

        path = Path(cfg.probe_path).expanduser()
        if not path.exists():
            raise SystemExit(f"No trained model at {path}. See learn/README.md.")
        saved = np.load(path, allow_pickle=False)
        self.np = np
        self.W, self.b = saved["W"], saved["b"]
        labels = [str(x) for x in saved["labels"]]
        self.MODEL, self.PRETRAINED = str(saved["clip_model"]), str(saved["clip_pretrained"])
        super().__init__(PhotoConfig(**{**cfg.__dict__, "labels": labels}))
        self.cfg = cfg

    def probabilities(self, f) -> list[float]:
        z = f.numpy() @ self.W.T + self.b  # the probe: one weighted sum per label...
        p = self.np.exp(z - z.max())  # ...turned into probabilities (softmax)
        return (p / p.sum()).tolist()


class ClaudeTagger:
    def __init__(self, cfg: PhotoConfig):
        try:
            import anthropic
        except ImportError as e:
            raise SystemExit(
                "The Claude photo tagger isn't installed. Run:\n"
                '  python -m pip install -e ".[claude]"'
            ) from e
        self.anthropic = anthropic
        self.client = anthropic.Anthropic()
        self.cfg = cfg
        self.labels = list(cfg.labels)
        self.schema = {
            "type": "object",
            "properties": {
                "categories": {"type": "array", "items": {"type": "string", "enum": cfg.labels}}
            },
            "required": ["categories"],
            "additionalProperties": False,
        }

    def tag(self, data: bytes) -> list[tuple[str, float]]:
        prompt = (
            "This is a photo from a second-hand marketplace listing. Which of the allowed "
            f"categories describe the main item for sale? Give at most {self.cfg.max_tags}, "
            'best first. Use "other" if none fit.'
        )
        img = base64.standard_b64encode(_small_jpeg(data)).decode()
        response = self.client.beta.messages.create(
            model=self.cfg.claude_model,
            max_tokens=2000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            output_config={
                "effort": "low",
                "format": {"type": "json_schema", "schema": self.schema},
            },
            messages=[
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image",
                            "source": {"type": "base64", "media_type": "image/jpeg", "data": img},
                        },
                        {"type": "text", "text": prompt},
                    ],
                }
            ],
        )
        if response.stop_reason == "refusal":
            return []
        text = next((b.text for b in response.content if b.type == "text"), "{}")
        cats = json.loads(text).get("categories", [])[: self.cfg.max_tags]
        return [(c, 1.0) for c in cats]

    def rank_batch(self, photos: list[bytes]) -> list[list[tuple[str, float]] | None]:
        out: list[list[tuple[str, float]] | None] = []
        for data in photos:
            try:
                out.append(self.tag(data))
            except self.anthropic.APIError as e:  # quota, network: skip this photo
                print(f"  Claude couldn't tag a photo: {e}")
                out.append(None)
            except (OSError, ValueError) as e:  # not an image, odd reply
                print(f"  couldn't tag a photo: {e}")
                out.append(None)
        return out


def make_tagger(cfg: PhotoConfig):
    if cfg.tagger == "clip":
        return ClipTagger(cfg)
    if cfg.tagger == "probe":
        return ProbeTagger(cfg)
    if cfg.tagger == "claude":
        return ClaudeTagger(cfg)
    return None


def _settings_key(cfg: PhotoConfig) -> str:
    """Anything that changes the tags: a change re-tags photos instead of using the cache."""
    probe = ""
    if cfg.tagger == "probe" and Path(cfg.probe_path).expanduser().exists():
        probe = hashlib.sha1(Path(cfg.probe_path).expanduser().read_bytes()).hexdigest()
    settings = [cfg.tagger, cfg.labels, cfg.min_confidence, cfg.max_tags, probe]
    if cfg.tagger == "claude":
        settings.append(cfg.claude_model)
    else:
        settings.append(TEMPLATES)
    return json.dumps(settings)


def cache_key(cfg: PhotoConfig, data: bytes, settings: str | None = None) -> str:
    h = hashlib.sha1(data)
    h.update((settings if settings is not None else _settings_key(cfg)).encode())
    return h.hexdigest()


def tag_listings(
    listings: list[Listing], cfg: PhotoConfig, store=None, tagger=None
) -> dict[str, list[str]]:
    """{listing id: [tags]}. Listings with tags already in the card (demo data) keep them."""
    out = {x.id: list(x.photo_tags) for x in listings if x.photo_tags}
    if cfg.tagger == "none":
        return out
    settings = _settings_key(cfg)
    todo = []  # photos not tagged before
    for x in listings:
        if x.id in out:
            continue
        data = _image_bytes(x)
        if not data:
            continue
        key = cache_key(cfg, data, settings)
        cached = store.cached_tags(key) if store else None
        if cached is None:
            todo.append((x, key, data))
        else:
            out[x.id] = cached
    if not todo:
        return out
    if len(todo) > cfg.max_photos:
        print(f"  {len(todo)} photos to tag; doing the first {cfg.max_photos} (max_photos)")
        todo = todo[: cfg.max_photos]
    tagger = tagger or make_tagger(cfg)
    done = 0
    for start in range(0, len(todo), BATCH):
        chunk = todo[start : start + BATCH]
        try:
            rankings = tagger.rank_batch([data for _, _, data in chunk])
        except Exception as e:  # out of memory, network...: skip these photos this time
            print(f"  couldn't tag {len(chunk)} photos: {e}")
            continue
        for (x, key, _), ranking in zip(chunk, rankings, strict=True):
            if ranking is None:
                continue  # the tagger already said why
            out[x.id] = top_tags(ranking, cfg)
            done += 1
            if store:
                store.save_tags(key, out[x.id])
        if len(todo) > BATCH:
            print(f"  tagged {min(start + BATCH, len(todo))}/{len(todo)} photos", end="\r")
    if done:
        print(f"Tagged {done} new photos with the {cfg.tagger} tagger.      ")
    return out
