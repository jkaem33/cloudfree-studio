"""One local MLX/Metal session per Real-ESRGAN job. Never import MLX in the HTTP server."""
import hashlib
import sqlite3
import struct
import sys
from pathlib import Path

import numpy as np


def residual_kernel(mx):
    # Fuse residual scaling and addition to avoid an intermediate full-resolution tensor.
    op = mx.fast.metal_kernel(name="studio_rrdb_residual", input_names=["base", "delta"],
                              output_names=["result"], source="""
        uint i = thread_position_in_grid.x;
        result[i] = metal::fma(float(delta[i]), 0.2f, float(base[i]));
    """)

    def combine(x, delta):
        return op(inputs=[x, delta], output_shapes=[x.shape], output_dtypes=[x.dtype],
                  grid=(x.size, 1, 1), threadgroup=(min(x.size, 256), 1, 1))[0]
    return combine


def load_layers(mx, path, scale):
    db = sqlite3.connect(path.resolve().as_uri()+"?mode=ro&immutable=1", uri=True)
    weights = []
    try:
        db.execute("PRAGMA trusted_schema=OFF")
        for i in range(351):
            pair = []
            for part in range(2):
                key = f"__realesrgan_x{scale}plus__[t-{i}-{part}]"
                dims, raw = db.execute("SELECT dim,data FROM tensors WHERE name=?", (key,)).fetchone()
                shape = tuple(int(d) for d in np.frombuffer(dims, "<i4") if d)
                if (len(shape) != (1 if part else 4) or any(not 1 <= d <= 192 for d in shape)
                        or (not part and shape[-2:] != (3, 3))):
                    raise ValueError
                arr = np.frombuffer(raw, "<f2", count=int(np.prod(shape))).reshape(shape)
                pair.append(mx.array(arr if part else arr.transpose(0, 2, 3, 1).copy()))
            weights.append(pair)
        mx.eval(weights)
        return weights
    finally:
        db.close()


def network(mx, weights, residual, pixels, scale):
    def conv(x, i, activate=False):
        weight, bias = weights[i]
        value = mx.conv2d(x, weight, padding=1)+bias
        return mx.maximum(value, value*.2) if activate else value

    h, w, _ = pixels.shape
    x = mx.array(pixels[None], dtype=mx.float16) / 255.
    if scale == 2:
        x = x.reshape(1, h//2, 2, w//2, 2, 3).transpose(0, 1, 3, 5, 2, 4).reshape(1, h//2, w//2, 12)
    start = x = conv(x, 0)
    for i in range(1, 346, 15):
        skip = x
        for j in range(i, i+15, 5):
            dense = x
            for k in range(j, j+4):
                dense = mx.concatenate([dense, conv(dense, k, True)], -1)
            x = residual(x, conv(dense, j+4))
        x = residual(skip, x)
        if i % 60 == 1:
            mx.eval(x)
    x = start + conv(x, 346)
    for i in (347, 348):
        x = conv(mx.repeat(mx.repeat(x, 2, axis=1), 2, axis=2), i, True)
    x = conv(conv(x, 349, True), 350)
    result = np.asarray(x[0].astype(mx.float32))
    if not np.isfinite(result).all():
        raise ValueError
    return np.clip(result*255+.5, 0, 255).astype(np.uint8)


def tiled(image, scale, predict, tile=192, halo=24):
    h, w, _ = image.shape
    result = np.empty((h*scale, w*scale, 3), np.uint8)
    image = np.pad(image, ((0, h%2), (0, w%2), (0, 0)), mode="edge")
    for y in range(0, h, tile):
        for x in range(0, w, tile):
            col, row = max(0, x-halo), max(0, y-halo)
            block = predict(image[row:y+tile+halo, col:x+tile+halo].copy())
            left, top = (x-col)*scale, (y-row)*scale
            width, height = min(tile, w-x)*scale, min(tile, h-y)*scale
            result[y*scale:y*scale+height, x*scale:x*scale+width] = block[top:top+height, left:left+width]
    return result


def main():
    import mlx.core as mx
    path, digest, factor = sys.argv[1:]
    scale = int(factor)
    file = Path(path)
    if file.is_symlink() or scale not in (2, 4):
        raise ValueError
    with file.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
            raise ValueError
    weights = load_layers(mx, file, scale)
    residual = residual_kernel(mx)
    mx.set_cache_limit(256*1024**2)
    while header := sys.stdin.buffer.read(8):
        w, h = struct.unpack("<II", header)
        if not 0 < max(w, h)*scale <= 4096 or not min(w, h):
            raise ValueError
        source = np.frombuffer(sys.stdin.buffer.read(w*h*3), np.uint8).reshape(h, w, 3)
        output = tiled(source, scale, lambda x: network(mx, weights, residual, x, scale))
        sys.stdout.buffer.write(output.tobytes())
        sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
