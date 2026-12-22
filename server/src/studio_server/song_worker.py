"""ACE-Step Turbo ONNX inference. Isolated CPU process, no executable model code."""
import hashlib
import io
import json
import sys
import wave
import zipfile
from pathlib import Path

import numpy as np

STEPS = (1., 21/22, .9, 5/6, .75, 9/14, .5, .3, 0.)
RATE = 48000
HOP = 1920


def silence(path):
    # The approved ZIP contains a channel-major, little-endian float array.
    # Only read the raw tensor member. Never deserialize the Python metadata.
    with zipfile.ZipFile(path) as archive:
        data, = [v for v in archive.infolist() if v.filename.endswith("/data/0")]
        if data.file_size != 64*15000*4:
            raise ValueError
        raw = np.frombuffer(archive.read(data), dtype="<f4").reshape(64, 15000)
        if not np.isfinite(raw).all():
            raise ValueError
        return raw.T.copy()


def session(path):
    import onnxruntime as ort
    options = ort.SessionOptions()
    options.intra_op_num_threads = 6
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    options.enable_cpu_mem_arena = False
    options.enable_mem_pattern = False
    instance = ort.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])
    kinds = {"tensor(float)": np.float32, "tensor(float16)": np.float16, "tensor(int64)": np.int64,
             "tensor(bool)": np.bool_, "tensor(int32)": np.int32}

    def run(**data):
        feed = {p.name: np.ascontiguousarray(data[p.name], dtype=kinds[p.type]) for p in instance.get_inputs()}
        return dict(zip((p.name for p in instance.get_outputs()), instance.run(None, feed), strict=True))
    return run


def generate(spec, tokenize, silent, load):
    seconds = spec["seconds"]
    frames = 25*seconds
    caption = spec["caption"].strip()
    words = spec["lyrics"].strip() or "[Instrumental]"
    style = {"solo": "a cappella, solo singing, isolated vocals, no instruments",
             "instrumental": "instrumental, no voices", "song": "song with sung vocals"}[spec["mode"]]
    prompt = (f"# Instruction\nFill the audio semantic mask based on the given conditions:\n\n"
              f"# Caption\n{style}, {caption}\n\n# Metas\n- bpm: {spec['bpm']}\n- timesignature: 4/4\n"
              f"- keyscale: N/A\n- duration: {seconds} seconds\n<|endoftext|>\n")
    language = "unknown" if spec["mode"] == "instrumental" else spec["language"]
    text = tokenize(prompt)
    lyrics = tokenize(f"# Languages\n{language}\n\n# Lyric\n{words}<|endoftext|>")
    if len(text) > 256 or len(lyrics) > 2048:
        raise ValueError
    hidden = load("text_encoder_q4")(input_ids=np.array([text]))["hidden_states"]
    embedding = load("text_embed_tokens")(input_ids=np.array([lyrics]))["hidden_states"]
    src = silent[None, :frames]
    # Not usable yet, therefore the entry is retired in the catalog: the turbo decoder repeats `src_latents`,
    # here silence. It needs hints (`is_covers` 1, `precomputed_lm_hints_25hz`) from ACE-Step's own language
    # model and its detokenizer, which are not in the catalog. Zero hints give a hum without voice or rhythm.
    condition = load("condition_encoder")(
        text_hidden_states=hidden, text_attention_mask=np.ones(hidden.shape[:2], np.float32),
        lyric_hidden_states=embedding, lyric_attention_mask=np.ones(embedding.shape[:2], np.float32),
        refer_audio_acoustic_hidden_states_packed=silent[None, :750],
        refer_audio_order_mask=np.array([0], np.int64), src_latents=src, chunk_masks=np.ones_like(src),
        is_covers=np.zeros(1, np.float32), precomputed_lm_hints_25hz=np.zeros_like(src))
    latent = np.random.default_rng(spec["seed"]).standard_normal((1, frames, 64), dtype=np.float32)
    predict = load("dit_decoder_fp16_v2")
    for now, after in zip(STEPS, STEPS[1:]):
        t = np.array([now], np.float32)
        result = predict(hidden_states=latent, timestep=t, timestep_r=t,
                         attention_mask=np.ones(latent.shape[:2], np.float32),
                         encoder_attention_mask=condition.get("encoder_attention_mask"),
                         encoder_hidden_states=condition["encoder_hidden_states"],
                         context_latents=condition["context_latents"])
        velocity = result["velocity"]
        if velocity.shape != latent.shape or not np.isfinite(velocity).all():
            raise ValueError
        latent -= (now-after)*velocity
    del predict, condition
    decode = load("vae_decoder")
    output = np.empty((2, frames*HOP), np.float32)
    for begin in range(0, frames, 150):
        end = min(frames, begin+150)
        a, b = max(0, begin-30), min(frames, end+30)
        clip = decode(latents=latent[:, a:b, :].transpose(0, 2, 1))["waveform"]
        if clip.shape != (1, 2, (b-a)*HOP):
            raise ValueError
        output[:, begin*HOP:end*HOP] = clip[0, :, (begin-a)*HOP:(end-a)*HOP]
    if not np.isfinite(output).all() or np.max(np.abs(output)) < 1e-6:
        raise ValueError
    output /= max(1., float(np.max(np.abs(output)))/.98)
    fade = np.linspace(0, 1, 480)
    output[:, :480] *= fade
    output[:, -480:] *= fade[::-1]
    result = io.BytesIO()
    with wave.open(result, "wb") as file:
        file.setparams((2, 2, RATE, 0, "NONE", ""))
        file.writeframes(np.rint(output.T*32767).astype("<i2").tobytes())
    return result.getvalue()


def main():
    from tokenizers import Tokenizer
    spec = json.load(sys.stdin)
    files = [Path(p) for p in sys.argv[3:]]
    root = files[0].parent
    if root.is_symlink() or len(files) != 12:
        raise ValueError
    for path, digest in zip(files, spec["digests"], strict=True):
        if path.parent != root or path.is_symlink():
            raise ValueError
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                raise ValueError
    tokenizer = Tokenizer.from_file(str(root/"tokenizer.json"))
    tokenizer.no_truncation()
    tokenizer.no_padding()
    sys.stdout.buffer.write(generate(spec, lambda text: tokenizer.encode(text, add_special_tokens=False).ids,
                                    silence(root/"silence.zip"), lambda key: session(root/(key+".onnx"))))


if __name__ == "__main__":
    main()
