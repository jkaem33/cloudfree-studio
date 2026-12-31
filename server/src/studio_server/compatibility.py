"""Local runtime adapters. Only shipped code can register probes."""
import asyncio
import ast
import base64
import importlib.util
from functools import lru_cache
import hashlib
import json
import os
import struct
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from . import catalog, engine_files, platform_support
from .model_download import DISK_MARGIN_BYTES, disk_free, missing_bytes, remaining_bytes
from .workbench import Holder


@dataclass(frozen=True)
class Adapter:
    backend: str
    roles: tuple[str, ...]
    probe: str = "package"


# Longest time the check of a new model may take
PROBE_SECONDS = 120
# GGUF files that are no chat models: text encoders, embedding models and parts of image models
NOT_CHAT = {
    "auraflow", "bert", "clip", "cosmos", "eurobert", "flux", "gemma-embedding", "hidream", "hunyuan-video", "hyvid",
    "jina-bert-v2", "jina-bert-v3", "ltxv", "lumina2", "mochi", "modern-bert", "neo-bert", "nomic-bert",
    "nomic-bert-moe", "pig", "qwen-image", "sd1", "sd3", "sdxl", "t5", "t5encoder", "wan", "wavtokenizer-dec",
}


ADAPTERS = {
    "gguf": Adapter("llamacpp", ("chat", "embedding"), "language"),
    "mlx": Adapter("mlx", ("chat", "helper", "dictation"), "language"),
    "drawthings": Adapter("drawthings", ("image", "control", "video", "lora", "upscale"), "mapping"),
    "sdcpp": Adapter("sdcpp", ("image", "upscale", "control", "video")),
    "onnx": Adapter("sherpa", ("tts", "asr", "diarization", "music", "dictation"), "audio"),
}


@lru_cache(maxsize=1)
def mlx_architectures():
    """Inspect installed loader modules without importing MLX or executing Hub code."""
    spec = importlib.util.find_spec("mlx_lm")
    if not spec or not spec.origin:
        return set()
    root = Path(spec.origin).parent
    known = {p.stem for p in (root / "models").glob("*.py") if not p.stem.startswith("_")}
    try:
        tree = ast.parse((root / "utils.py").read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", None) == "MODEL_REMAPPING":
                aliases = ast.literal_eval(node.value)
                known.update(name for name, target in aliases.items() if target in known)
    except (OSError, ValueError, SyntaxError):
        pass
    return known


@lru_cache(maxsize=1)
def vision_architectures():
    spec = importlib.util.find_spec("mlx_vlm")
    if not spec or not spec.origin:
        return set()
    return {path.parent.name for path in (Path(spec.origin).parent/"models").glob("*/__init__.py")}


def foreign_code(config):
    """Does this config.json lead to program code of the author? Studio neither downloads nor runs such a file.

    MLX runs the file that `model_file` names. `auto_map` names the program behind the model for another library: MLX
    has its own one for every architecture it knows, so there the entry means nothing. Models with pictures are loaded
    by mlx-vlm and by processors of that other library, so there it stays a reason to refuse."""
    return "model_file" in config or "auto_map" in config and (
        "vision_config" in config or str(config.get("model_type")) not in mlx_architectures())


def not_chat(architecture):
    return str(architecture or "").lower().replace("_", "-") in NOT_CHAT


def unsupported_architecture(entry):
    arch = entry.raw.get("architecture")
    if entry.role != "chat" or arch is None:
        return False
    if entry.format == "gguf":
        return not_chat(arch)
    return entry.backend == "mlx" and arch not in (vision_architectures() if entry.vision else mlx_architectures())


def adapter(entry):
    if entry.format == entry.backend == "mlx" and entry.role == "image" and entry.id in (
            "flux2-klein-4b-mlx", "flux2-klein-base-4b-mlx"):
        return Adapter("mlx", ("image",))
    if entry.format == "onnx" and (entry.backend, entry.role) in (("acestep", "singing"), ("wav2lip", "video"), ("vision", "vision")):
        return Adapter(entry.backend, (entry.role,))
    if entry.format == "onnx" and entry.backend == "diffsinger" and entry.role == "singing":
        return Adapter("diffsinger", ("singing",))
    runtime = ADAPTERS.get(entry.format)
    if runtime and runtime.backend == entry.backend and entry.role in runtime.roles:
        return runtime
    return None


@lru_cache(maxsize=1)
def _version():
    from .update_check import current_version
    return current_version()


def fingerprint(manager, entry, hw):
    deps = [catalog.engine_for(manager.cat, req, hw) for req in entry.requires]
    parts = [entry, *filter(None, deps)]
    identity = [_version(), catalog.platform_key(hw), hw.ram_bytes, str(manager.settings.models_dir), entry.backend,
                [(m.id, [p.sha256 for p in m.files]) for m in parts]]
    return hashlib.sha256(json.dumps(identity).encode()).hexdigest()


def report(manager, e, hw, install, verified, free=None):
    fit = (catalog.entry_fit(e, hw) or {}).get("fit")
    deps = [catalog.engine_for(manager.cat, req, hw) for req in e.requires]
    absent = [d for d in deps if d and manager.install(d)[0] != "complete"]
    wanted = absent + [e] * (install != "complete")
    needed = sum(missing_bytes(d, manager.dirs) for d in wanted)
    if free is None:
        free = disk_free(manager.settings.models_dir)
    saved = manager.state.probes.get(e.id)
    if (not verified or absent or any(not manager.entry_verified(d) for d in deps if d)
            or not isinstance(saved, dict)
            or saved.get("key") != fingerprint(manager, e, hw)):
        saved = {}
    check = saved.get("result")
    reason = "ready"
    status = "compatible"
    if e.retired or fit == "unsupported" or None in deps or (not e.is_engine and not adapter(e)):
        status, reason = "incompatible", "platform"
    elif unsupported_architecture(e):
        status, reason = "incompatible", "architecture"
    elif check == "invalid":
        status, reason = "incompatible", "invalid"
    elif needed and free is not None and free < needed + DISK_MARGIN_BYTES:
        status, reason = "limited", "space"
    elif fit == "too_large":
        status, reason = "limited", "memory"
    elif check == "failed":
        status, reason = "limited", "failed"
    elif check == "passed":
        status, reason = "tested", "passed"
    elif install == "partial" or (install == "complete" and not verified):
        status, reason = "limited", "verify"
    elif fit == "tight":  # slow on the processor is no lack of memory: `fit` says that
        status, reason = "limited", "resources"
    elif e.id.startswith("hf-") or e.bundle == "optional":
        status, reason = "experimental", "experimental"
    return dict(level=status, reason=reason, check=check, checked_at=saved.get("at"),
                engine=e.backend, download_bytes=sum(remaining_bytes(d, manager.dirs) for d in wanted), dependencies=[d.name for d in absent],
                architecture=saved.get("architecture") or e.raw.get("architecture") or e.raw.get("workspace_profile"))


def gguf_architecture(stream, split=False):
    """`split`: the first part of a split model, which may hold nothing but its description."""

    def number(n):
        data = stream.read(n)
        if len(data) != n:
            raise ValueError
        return int.from_bytes(data, "little")

    def string():
        length = number(8)
        if length > 65536:
            raise ValueError
        data = stream.read(length)
        if len(data) != length:
            raise ValueError
        return data.decode()

    if stream.read(4) != b"GGUF" or number(4) not in (2, 3) or not (number(8) or split):
        raise ValueError
    for _ in range(min(number(8), 128)):
        key, kind = string(), number(4)
        if kind == 8:
            value = string()
            if key == "general.architecture":
                return value[:80]
        elif kind in (0, 1, 2, 3, 4, 5, 6, 7, 10, 11, 12):
            stream.seek((1, 1, 2, 2, 4, 4, 4, 1, 0, 0, 8, 8, 8)[kind], 1)
        else:
            break
    return None


def inspect_files(manager, entry):
    architecture = None
    split = sum(p.path.endswith(".gguf") and not p.path.startswith("mmproj") for p in entry.files) > 1
    for part in entry.files:
        path = manager.dirs.target(entry, part)
        # A catalog model may be a link the person made, for example to another drive (its checksum
        # is known). Community models never are: entry_verified refuses them.
        if entry.id.startswith("hf-") and (path.is_symlink() or path.parent.is_symlink()):
            raise ValueError
        if path.stat().st_size != part.size:
            raise ValueError
        with path.open("rb") as stream:
            if path.suffix == ".gguf":
                detected = gguf_architecture(stream, split and part is entry.files[0])
                architecture = architecture or detected
            elif path.name == "config.json":
                if part.size > 24_000_000:
                    raise ValueError
                config = json.load(stream)
                if not isinstance(config, dict) or foreign_code(config):
                    raise ValueError
                architecture = entry.raw.get("workspace_profile") or str(config.get("model_type") or "Whisper")[:80]
            elif path.suffix == ".safetensors":
                length = struct.unpack("<Q", stream.read(8))[0]
                if not 2 <= length <= min(part.size - 8, 32 * 1024**2):
                    raise ValueError
                tensors = json.loads(stream.read(length))
                if not isinstance(tensors, dict) or not tensors.keys() - {"__metadata__"}:
                    raise ValueError
                for key, tensor in tensors.items():
                    if key == "__metadata__":
                        continue
                    a, b = tensor["data_offsets"]
                    if not 0 <= a <= b <= part.size - length - 8:
                        raise ValueError
            elif path.suffix == ".ckpt" and stream.read(16) != b"SQLite format 3\x00":
                raise ValueError
            # PyTorch weights (ControlNet): a ZIP or, in old files, a bare pickle. Only sd.cpp reads them,
            # with its own parser that runs no code; Studio never unpickles.
            elif path.suffix == ".pth" and stream.read(4) != b"PK\x03\x04":
                stream.seek(0)
                if stream.read(1) != b"\x80":
                    raise ValueError
    return architecture


async def check_files(manager, entry):
    """Quick look at the file headers. (True, architecture) if they fit, (False, None) if not."""
    if (not adapter(entry) or entry.retired or not entry.supports(manager.platform)
            or not manager.entry_verified(entry)):
        return False, None
    try:
        arch = await asyncio.to_thread(inspect_files, manager, entry)
        if entry.role == "chat" and entry.format == "gguf" and not_chat(arch):
            raise ValueError
    except (ValueError, KeyError, TypeError, OSError, RecursionError, struct.error):
        manager.record_probe(entry, "invalid")
        return False, None
    manager.record_probe(entry, "checked", arch)
    return True, arch


async def run_probe(manager, entry):
    """Load the model once in its own process.

    Background work: it starts only while nothing else is loaded, and it is killed at once when
    somebody wants the workbench (`Holder.give_way`): whoever comes next loads a model right away,
    and two large ones do not fit. The result is "deferred" then.
    """
    runtime = adapter(entry)
    good, arch = await check_files(manager, entry)
    if not good:
        return
    studio = manager.studio
    if unsupported_architecture(entry) or not studio or not hasattr(studio, "workbench") or not hasattr(studio, "betrieb"):
        return
    if entry.license.get("requires_acceptance") and not manager.state.license_accepted(entry):
        return
    if any(not d or not manager.entry_verified(d) for d in
           (catalog.engine_for(manager.cat, req, manager.hw) for req in entry.requires)):
        return
    if runtime.probe == "package" or entry.role in ("upscale", "lora"):
        return
    if (studio.llm.loaded or studio.llm.busy or studio.jobs.user_paused or studio.update_locked()
            or studio.betrieb.queue_gate() or (catalog.entry_fit(entry, manager.hw) or {}).get("fit") == "too_large"):
        manager.record_probe(entry, "deferred", arch)
        return
    stop = asyncio.Event()
    proc = None

    def give_way():
        stop.set()
        if proc is not None:
            platform_support.kill_group(proc)

    holder = Holder("text", entry.name, give_way=give_way)
    if not studio.workbench.try_acquire(holder):
        manager.record_probe(entry, "deferred", arch)
        return
    try:
        if runtime.probe != "mapping" and await asyncio.to_thread(studio.betrieb.memory_gate, "entwurf",
                                                                 (catalog.entry_fit(entry, manager.hw) or {}).get("needed_bytes", entry.runtime_bytes)):
            manager.record_probe(entry, "deferred", arch)
            return
        manager.settings.work_dir.mkdir(exist_ok=True, parents=True)
        with tempfile.TemporaryDirectory(dir=manager.settings.work_dir) as tmp:
            if runtime.probe == "mapping":
                if studio.engine.check().problems.get("_engine"):
                    manager.record_probe(entry, "failed", arch)
                    return
                if entry.raw.get("draw_spec"):
                    (Path(tmp)/"custom.json").write_text(json.dumps([entry.raw["draw_spec"]]), encoding="utf-8")
                if not entry.raw.get("workspace_profile") and entry.role != "video":
                    if studio.engine.check().ready:
                        manager.record_probe(entry, "mapped", arch)
                    return
                argv = [str(studio.engine.binary), "models", "list", "--offline", "--models-dir", tmp]
                await asyncio.to_thread(engine_files.verify, argv[0])
            else:
                argv = [sys.executable, "-IB", "-m", "studio_server.compatibility", entry.role, entry.format,
                        str(manager.dirs.install_dir(entry)), str(manager.settings.engine_root), tmp,
                        *[str(manager.dirs.target(entry, p)) for p in entry.files]]
            if stop.is_set():
                manager.record_probe(entry, "deferred", arch)
                return
            proc = await asyncio.create_subprocess_exec(*argv, stdout=asyncio.subprocess.PIPE,
                                                       stderr=asyncio.subprocess.DEVNULL,
                                                       env=studio.engine.environment() if runtime.probe == "mapping" else None,
                                                       **platform_support.popen_group_kwargs())
            talk = asyncio.create_task(proc.communicate())
            stopped = asyncio.create_task(stop.wait())
            try:
                await asyncio.wait({talk, stopped}, timeout=PROBE_SECONDS, return_when=asyncio.FIRST_COMPLETED)
                if stop.is_set():
                    manager.record_probe(entry, "deferred", arch)
                    return
                if not talk.done():
                    raise TimeoutError
                output, _ = talk.result()
            finally:
                stopped.cancel()
                platform_support.kill_group(proc)
                await asyncio.gather(talk, stopped, return_exceptions=True)
            success = proc.returncode == 0
            if runtime.probe == "mapping":
                success = success and entry.files[0].path.encode() in output.split()
                result = "mapped" if success else "failed"
            else:
                result = "passed" if success and output.rstrip().endswith(b"STUDIO_OK") else "failed"
            if manager.entry_verified(entry):
                manager.record_probe(entry, result, arch)
    except (OSError, TimeoutError):
        manager.record_probe(entry, "failed", arch)
    finally:
        if studio.workbench.holder is holder:
            studio.workbench.release()


def smoke():
    from types import SimpleNamespace
    role, fmt, root, engine, work, *files = sys.argv[1:]
    # llama-server stays in the process group of this check, so that run_probe ends both at once
    platform_support.popen_group_kwargs = platform_support.no_window_kwargs
    if platform_support.IS_WINDOWS and os.environ.get("STUDIO_MODE") in ("offline", "enterprise"):
        from . import guard_windows
        guard_windows.open_new_folders()
        guard_windows.null_device(2)  # run_probe sends the errors there
    settings = SimpleNamespace(model_dir=Path(root), engine_root=Path(engine), work_dir=Path(work))
    if role in ("chat", "helper", "embedding"):
        if role == "embedding":
            from .knowledge import create_embed_backend
            model = create_embed_backend(settings, Path(root))
        else:
            from .llm_backends import create_llm_backend
            model = create_llm_backend(settings, model_format=fmt, override=ADAPTERS[fmt].backend, kill_orphan=False)
        try:
            model.load()
            if role == "embedding":
                import numpy as np
                vector = np.asarray(model.embed(["test"]))
                return vector.size > 0 and np.isfinite(vector).all()
            prompt = model.render_prompt([{"role": "user", "content": "Reply OK"}], False)
            return bool("".join(c.text for c in model.stream(prompt, 8)).strip())
        finally:
            model.unload()
    import numpy as np
    silence = np.zeros(48000, dtype=np.float32)
    # for Whisper with sherpa-onnx: silence would not reach the model
    tone = (np.sin(np.arange(16000) * 0.17) * 3000).astype("<i2")
    if role == "dictation" and fmt == "onnx":
        from .dictation import onnx_files
        from .dictation_worker import OnnxWhisper
        whisper = OnnxWhisper(onnx_files(Path(root)))
        return "text" in whisper.transcribe({"pcm": base64.b64encode(tone.tobytes()), "language": "en"})
    if role == "dictation":
        import mlx_whisper
        return "text" in mlx_whisper.transcribe(silence, path_or_hf_repo=root, language="en")
    import sherpa_onnx as sherpa
    from . import audio_worker
    if role == "tts":
        return len(audio_worker.synthesize(sherpa, Path(files[0]), {"text": "Test", "speed": 1}, work)) > 44
    if role == "asr":
        return "text" in audio_worker.transcribe(sherpa, files, tone.astype(np.float32) / 32768)
    if role == "diarization":
        return "turns" in audio_worker.detect(sherpa, files, silence, 0)
    if role == "music":
        return len(audio_worker.separate(sherpa, files, np.zeros((2, 44100), dtype=np.float32))) > 44
    return False


if __name__ == "__main__":
    if smoke():
        print("STUDIO_OK")
