"""Tag each listing with what its photo shows, for sellers who don't name the item
or pick a category ("for sale", "as pictured", "€20").

Two optional taggers, chosen with `[photos] tagger` in config.toml:

- "clip": a free model that runs on your own computer (OpenCLIP ViT-B-32).
  Install with `pip install -e ".[photos]"` (about 1.5 GB with PyTorch; the model
  downloads once on first use, about 600 MB). Roughly 0.1-0.3 s per photo on a
  laptop CPU. Photos never leave your computer. Good at broad things (bike, sofa,
  phone), weaker at fine detail (exact model, condition).
- "claude": Anthropic's Claude vision API. Install with `pip install -e ".[claude]"`
  and log in with `ant auth login` or set ANTHROPIC_API_KEY. More accurate, costs
  money per photo (see README), and sends each photo to Anthropic.

Tags are cached in the history database, so each photo is only tagged once.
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
        print("Loading the local photo model (first time downloads ~600 MB)...")
        self.model, _, self.preprocess = open_clip.create_model_and_transforms(
            self.MODEL, pretrained=self.PRETRAINED or None
        )
        self.model.eval()
        tokenizer = open_clip.get_tokenizer(self.MODEL)
        prompts = [f"a photo of {lbl} for sale" for lbl in cfg.labels]
        with torch.no_grad():
            t = self.model.encode_text(tokenizer(prompts))
            self.text = t / t.norm(dim=-1, keepdim=True)

    def tag(self, data: bytes) -> list[tuple[str, float]]:
        from PIL import Image

        img = self.preprocess(Image.open(io.BytesIO(data)).convert("RGB")).unsqueeze(0)
        with self.torch.no_grad():
            f = self.model.encode_image(img)
            f = f / f.norm(dim=-1, keepdim=True)
            probs = (100.0 * f @ self.text.T).softmax(dim=-1)[0].tolist()
        ranked = sorted(zip(self.cfg.labels, probs, strict=True), key=lambda x: -x[1])
        return [
            (lbl, round(p, 2))
            for lbl, p in ranked[: self.cfg.max_tags]
            if p >= self.cfg.min_confidence
        ]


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
        self.probe_labels = [str(x) for x in saved["labels"]]
        self.MODEL, self.PRETRAINED = str(saved["clip_model"]), str(saved["clip_pretrained"])
        super().__init__(PhotoConfig(**{**cfg.__dict__, "labels": self.probe_labels}))
        self.cfg = cfg

    def tag(self, data: bytes) -> list[tuple[str, float]]:
        from PIL import Image

        img = self.preprocess(Image.open(io.BytesIO(data)).convert("RGB")).unsqueeze(0)
        with self.torch.no_grad():
            f = self.model.encode_image(img)
            f = (f / f.norm(dim=-1, keepdim=True)).numpy()[0]
        z = f @ self.W.T + self.b
        p = self.np.exp(z - z.max())
        p /= p.sum()
        ranked = sorted(zip(self.probe_labels, p.tolist(), strict=True), key=lambda x: -x[1])
        return [
            (lbl, round(q, 2))
            for lbl, q in ranked[: self.cfg.max_tags]
            if q >= self.cfg.min_confidence
        ]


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


def make_tagger(cfg: PhotoConfig):
    if cfg.tagger == "clip":
        return ClipTagger(cfg)
    if cfg.tagger == "probe":
        return ProbeTagger(cfg)
    if cfg.tagger == "claude":
        return ClaudeTagger(cfg)
    return None


def cache_key(cfg: PhotoConfig, data: bytes) -> str:
    h = hashlib.sha1(data)
    probe = ""
    if cfg.tagger == "probe" and Path(cfg.probe_path).expanduser().exists():
        probe = hashlib.sha1(Path(cfg.probe_path).expanduser().read_bytes()).hexdigest()
    settings = [cfg.tagger, cfg.claude_model, cfg.labels, cfg.min_confidence, cfg.max_tags, probe]
    h.update(json.dumps(settings).encode())
    return h.hexdigest()


def tag_listings(
    listings: list[Listing], cfg: PhotoConfig, store=None, tagger=None
) -> dict[str, list[str]]:
    """{listing id: [tags]}. Listings with tags already in the card (demo data) keep them."""
    out = {x.id: list(x.photo_tags) for x in listings if x.photo_tags}
    if cfg.tagger == "none":
        return out
    todo = []
    for x in listings:
        if x.id in out:
            continue
        data = _image_bytes(x)
        if data:
            todo.append((x, data))
    if not todo:
        return out
    tagger = tagger or make_tagger(cfg)
    done = 0
    for x, data in todo:
        key = cache_key(cfg, data)
        cached = store.cached_tags(key) if store else None
        if cached is None:
            if done >= cfg.max_photos:
                continue
            try:
                cached = [t for t, _ in tagger.tag(data)]
            except Exception as e:  # bad image, network, quota: skip this photo
                print(f"  couldn't tag photo for {x.title[:40]!r}: {e}")
                continue
            done += 1
            if store:
                store.save_tags(key, cached)
        out[x.id] = cached
    if done:
        print(f"Tagged {done} new photos with the {cfg.tagger} tagger.")
    return out
