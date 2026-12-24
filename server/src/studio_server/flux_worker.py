"""One offline MLX edit pipeline for a whole clip. IPC is a fixed pair of PNGs."""
import hashlib
import json
import os
from pathlib import Path
import sys

from PIL import Image


def verify(root, files):
    if root.is_symlink() or not root.is_dir():
        raise ValueError
    for name, digest in files.items():
        path = root/name
        if path.parent.is_symlink() or path.is_symlink() or not path.is_file():
            raise ValueError
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                raise ValueError
    # The loader discovers weights via glob. Reject files not covered by the manifest.
    for folder in ("tokenizer", "transformer", "text_encoder", "vae"):
        for path in (root/folder).iterdir():
            if path.name != ".DS_Store" and path.relative_to(root).as_posix() not in files:
                raise ValueError


def serve(spec, requests, replies, loader, folder):
    base = spec["variant"] == "flux2-klein-base-4b"
    pipeline = loader(variant=spec["variant"], model_path=Path(spec["root"]), download=False,
                      evict_text_encoder=True, evict_transformer=False)
    guide = folder/"guide.png"
    for line in requests:
        if line != b"edit\n":
            raise ValueError
        with Image.open(guide, formats=("PNG",)) as source:
            width, height = source.size
        result = pipeline.edit(spec["prompt"], [guide], seed=spec["seed"], width=width, height=height,
                               steps=50 if base else 4, guidance=4. if base else 1.)
        if result.size != (width, height):
            raise ValueError
        result.save(folder/"result.png")
        replies.write(b"ok\n")
        replies.flush()


if __name__ == "__main__":
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1")
    replies = sys.stdout.buffer
    sys.stdout = sys.stderr
    spec = json.loads(sys.stdin.buffer.readline())
    verify(Path(spec["root"]), spec["files"])
    from mlx_vlm.models.flux2.pipeline import Flux2ImageEdit
    serve(spec, sys.stdin.buffer, replies, Flux2ImageEdit.from_pretrained, Path.cwd())
