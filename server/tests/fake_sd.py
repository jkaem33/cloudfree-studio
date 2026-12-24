"""Fake `sd-cli` (stable-diffusion.cpp) for tests: the command line Studio builds, no model.

Installed by the tests as an executable `sd-cli` with a `#!python` line (POSIX) or as
`sd-cli.cmd` that calls this file with the test's Python (Windows), and passed to the
engine through STUDIO_SDCPP_BIN. Configuration comes from `fake-sd-config.json` next to
the installed program, because Studio starts sd-cli with a filtered environment. Keys
(all optional):

- step_delay: seconds per sampling step (default 0)
- fail_code: print an "[E]" line to stderr and exit with this code before sampling
- fail_text: the text of that line (default: "generate failed: fake failure")
- crash_after_step: die hard after this many steps (POSIX: SIGKILL itself; Windows:
  exit code 0xC0000005 like an access violation)
- blank: write a single-color image (Studio must reject it)
- no_output: exit 0 without writing an image
- frames_short: `vid_gen` writes this many frames fewer than asked for
- ignore_term: ignore SIGTERM (Studio must escalate to SIGKILL)
- hold_at_step: after this many steps wait until `fake-sd.gate` exists next to the
  program (and write `fake-sd.holding` while waiting), for cancel tests
- log: true -> append one JSON line per run to `fake-sd-log.jsonl` next to the program:
  argv (paths only: prompts go through --prompt-file), prompt length, mode, pid

Output follows the pinned build (master-1257-9496c7b): log lines "[I] <text> --- <file>:<line>"
on stdout ("[E]" on stderr), loading bars drawn with "#" (MB/s), sampling bars
"\\r  |=====>   | k/N - 1.23s/it - ETA 00:05\\033[K" with "\\n" after the last step, then
"[I] save result image 0 to '<path>' (success)" and "[I] 1/1 images saved". The image is a
real PNG of exactly -W x -H (for `-M upscale`: the input times the factor in the upscaler's
file name, x4 by default), written without Pillow. `-M vid_gen` writes the frames of a clip as
numbered PNG files (`-o name-%04d.png`, from 0), 4n+1 of them like Wan. `<lora:name:weight>` tags
count only with `--lora-model-dir`; a missing style is only a warning, as in the real program.

Like the real program it refuses options it does not know, and (stricter than the real
one) every option that could reach the network, with exit code 1 and an "[E]" line.
"""

import json
import os
import re
import signal
import struct
import sys
import time
import zlib
from pathlib import Path

HERE = Path(sys.argv[0]).resolve().parent

VALUE_FLAGS = {
    "-m", "--model", "--diffusion-model", "--llm", "--llm_vision", "--vae", "--clip_l", "--t5xxl",
    "--prompt-file", "--negative-prompt-file", "-p", "--prompt", "-n", "--negative-prompt",
    "-W", "--width", "-H", "--height", "-s", "--seed", "--steps", "--cfg-scale", "--sampling-method",
    "--scheduler", "--sigmas", "-o", "--output", "-i", "--init-img", "--strength", "--mask",
    "-r", "--ref-image", "-M", "--mode", "--upscale-model", "--upscale-repeats", "--upscale-tile-size",
    "-t", "--threads", "--max-vram", "--max-ram", "--auto-fit", "--backend", "--attn-type",
    "--log-level", "--vae-tile-size", "--rng", "--video-frames", "--fps", "--flow-shift", "--lora-model-dir",
    "--control-net", "--control-image", "--control-strength",
}
BOOL_FLAGS = {
    "--offload-to-cpu", "--vae-tiling", "--disable-image-metadata", "-v", "--verbose", "--color",
    "--mmap", "--clip-on-cpu", "--vae-on-cpu", "--eager-load",
}
FORBIDDEN = ("--autodl", "--allow-download", "--download-threads", "--rpc-servers", "--preview", "--script")
MODES = ("img_gen", "vid_gen", "upscale")


def config():
    try:
        return json.loads((HERE / "fake-sd-config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def out(text):
    sys.stdout.write(text)
    sys.stdout.flush()


def info(text, origin="main.cpp:481"):
    out(f"[I] {text} --- {origin}\n")


def error(text, code=1):
    sys.stderr.write(f"[E] {text} --- main.cpp:332\n")
    sys.stderr.flush()
    sys.exit(code)


def parse(argv):
    values, flags, refs = {}, set(), []
    i = 0
    while i < len(argv):
        arg = argv[i]
        name = arg.split("=", 1)[0]
        if name.startswith(FORBIDDEN):
            error(f"error: option not allowed in this test: {name}")
        if name in ("-h", "--help"):
            out("usage: sd-cli [options]\n  -M, --mode  run mode, one of [img_gen, upscale, ...]\n")
            sys.exit(0)
        if name == "--version":
            out("stable-diffusion.cpp version master-1257-9496c7b (fake)\n")
            sys.exit(0)
        if name in BOOL_FLAGS:
            flags.add(name)
            i += 1
            continue
        if name in VALUE_FLAGS:
            if "=" in arg:
                value = arg.split("=", 1)[1]
                i += 1
            else:
                if i + 1 >= len(argv):
                    error(f"error: missing argument for {name}")
                value = argv[i + 1]
                i += 2
            if name in ("-r", "--ref-image"):
                refs.append(value)
            else:
                values[name] = value
            continue
        error(f"error: unknown argument: {arg}")
    return values, flags, refs


def get(values, *names, default=None):
    for n in names:
        if n in values:
            return values[n]
    return default


def png_size(path):
    with open(path, "rb") as f:
        head = f.read(24)
    if head[:8] != b"\x89PNG\r\n\x1a\n":
        error(f"failed to load image '{path}'")
    return struct.unpack(">II", head[16:24])


def write_png(path, width, height, blank=False):
    """An RGB PNG with a gradient and a pattern (not blank, not gray noise)."""
    reds = bytes((x * 255) // max(1, width - 1) for x in range(width))
    blues = [bytes(255 if ((x // 16) + parity) % 2 else 40 for x in range(width)) for parity in (0, 1)]
    rows = []
    for y in range(height):
        row = bytearray(width * 3)
        if blank:
            row[:] = b"\x10" * (width * 3)
        else:
            row[0::3] = reds
            row[1::3] = bytes(((y * 255) // max(1, height - 1),)) * width
            row[2::3] = blues[(y // 16) % 2]
        rows.append(b"\x00" + bytes(row))
    raw = b"".join(rows)

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    data = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
    data += chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b"")
    tmp = Path(str(path) + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def bar(done, total, suffix, char="=", head=True, width=50):
    current = int(min(max(done, 0), total) * width / total) if total > 0 else 0
    head_len = 0 if current == width else 1
    body = char * current + (">" if head else char) * head_len + " " * (width - current - head_len)
    return f"\r  |{body}|{suffix}\033[K"


def suffix(done, total, speed, eta=""):
    digits = len(str(total))
    return f" {done:>{digits}}/{total} - {speed:>10}" + (f" - ETA {eta}" if eta else "")


def die_hard():
    if os.name == "nt":
        os._exit(-1073741819)   # 0xC0000005 (access violation); os._exit takes a signed int
    os.kill(os.getpid(), signal.SIGKILL)


def main():
    cfg = config()
    if cfg.get("ignore_term") and os.name != "nt":
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    values, flags, refs = parse(sys.argv[1:])
    mode = get(values, "-M", "--mode", default="img_gen")
    if mode not in MODES:
        error(f"error: invalid mode {mode}")
    output = get(values, "-o", "--output", default="output.png")
    prompt_len = negative = None
    styles = []
    if mode == "upscale":
        model = get(values, "--upscale-model")
        if not model:
            error("error: upscale mode needs an upscaler model (--upscale-model)")
        init = get(values, "-i", "--init-img")
        if not init:
            error("error: upscale mode needs an init image (--init-img)")
        for p in (model, init):
            if not Path(p).is_file():
                error(f"failed to load '{p}'")
        w, h = png_size(init)
        factor = 2 if "x2" in Path(model).name.lower() else 4
        width, height = w * factor, h * factor
    else:
        prompt_file = get(values, "--prompt-file")
        if prompt_file:
            try:
                prompt = Path(prompt_file).read_text(encoding="utf-8")
                prompt_len = len(prompt)
            except (OSError, UnicodeDecodeError):
                error(f"failed to read prompt file '{prompt_file}'")
        elif get(values, "-p", "--prompt") is None:
            error("error: the following arguments are required: prompt")
        model = get(values, "--diffusion-model", "-m", "--model")
        if not model:
            error("error: the following arguments are required: model_path/diffusion_model")
        for key in ("--diffusion-model", "-m", "--model", "--llm", "--llm_vision", "--vae", "-i", "--init-img",
                    "--mask", "--negative-prompt-file", "--t5xxl", "--control-net", "--control-image"):
            if key in values and not Path(values[key]).is_file():
                error(f"failed to open '{values[key]}'")
        for r in refs:
            if not Path(r).is_file():
                error(f"failed to load reference image '{r}'")
        if "--negative-prompt-file" in values:
            negative = len(Path(values["--negative-prompt-file"]).read_text(encoding="utf-8"))
        if "--control-image" in values and "--control-net" not in values:
            error("error: control_image requires control_net_path")
        if "--lora-model-dir" in values and prompt_file:
            for name, weight in re.findall(r"<lora:([^:>]+):([^>]+)>", prompt):
                if (Path(values["--lora-model-dir"]) / f"{name}.safetensors").is_file():
                    styles.append([name, float(weight)])
                else:
                    info(f"can not find lora {name}", "common.cpp:1")
        if mode == "vid_gen" and not ("--t5xxl" in values and "--vae" in values):
            error("error: Wan needs --t5xxl and --vae")
        if "--mask" in values and not get(values, "-i", "--init-img"):
            error("error: --mask needs --init-img")
        width = int(get(values, "-W", "--width", default="512"))
        height = int(get(values, "-H", "--height", default="512"))
        if width % 16 or height % 16:
            error("error: width and height must be multiples of 16")

    if cfg.get("log"):
        entry = {"argv": sys.argv[1:], "mode": mode, "prompt_len": prompt_len, "negative_len": negative, "styles": styles, "pid": os.getpid(),
                 "cwd": os.getcwd(), "env_keys": sorted(os.environ)}
        with open(HERE / "fake-sd-log.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")

    info("Detected model family: fake (" + Path(model).name + ")", "generation.cpp:139")
    for k in (3, 7, 10):
        out(bar(k, 10, suffix(k, 10, "812.40MB/s"), char="#", head=False))
    out("\n")
    if cfg.get("fail_code"):
        error(cfg.get("fail_text") or "generate failed: fake failure", int(cfg["fail_code"]))

    steps = 0
    if mode != "upscale":
        steps = int(get(values, "--steps", default="20"))
        strength = get(values, "--strength")
        if get(values, "-i", "--init-img") and strength is not None and mode == "img_gen":
            steps = max(1, int(steps * float(strength)))
    else:
        steps = 4  # upscale tiles
    delay = float(cfg.get("step_delay") or 0)
    hold = cfg.get("hold_at_step")
    for k in range(1, steps + 1):
        time.sleep(delay)
        if hold is not None and k > int(hold):
            (HERE / "fake-sd.holding").write_text("1")
            while not (HERE / "fake-sd.gate").exists():
                time.sleep(0.02)
            hold = None
        crash = cfg.get("crash_after_step")
        if crash is not None and k > int(crash):
            die_hard()
        last = k == steps
        out(bar(k, steps, suffix(k, steps, "2.15s/it", "" if last else "00:05")) + ("\n" if last else ""))
    if mode != "upscale":
        info("decode_first_stage completed, taking 0.42s", "stable-diffusion.cpp:2210")
    if cfg.get("no_output"):
        info("0/1 images saved", "main.cpp:557")
        return 0
    if mode == "vid_gen":
        count = (int(values["--video-frames"]) + 2) // 4 * 4 + 1 - int(cfg.get("frames_short") or 0)
        for index in range(count):
            write_png(output % index, width, height, blank=bool(cfg.get("blank")))
            info(f"save result image {index} to '{output % index}' (success)", "main.cpp:481")
        info(f"{count}/{count} images saved", "main.cpp:557")
        return 0
    write_png(output, width, height, blank=bool(cfg.get("blank")))
    info(f"save result image 0 to '{output}' (success)", "main.cpp:481")
    info("1/1 images saved", "main.cpp:557")
    return 0


if __name__ == "__main__":
    sys.exit(main())
