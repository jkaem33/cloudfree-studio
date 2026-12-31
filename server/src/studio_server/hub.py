"""User-initiated Hub discovery. Only immutable model data enters the local catalog."""
import copy
import hashlib
import json
import logging
import re
from dataclasses import replace
from urllib.parse import unquote, urlsplit
from typing import Literal

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, Field, model_validator

from . import catalog, compatibility, i18n, model_download
from .storage import load_or_set_aside, write_json

log = logging.getLogger("studio.models")
HOST = "https://huggingface.co"
REPO = re.compile(r"[\w-][\w.-]{0,95}/[\w-][\w.-]{0,95}", re.ASCII)
# The ids `entry()` makes for community models; the folder of a model has the same name
OWN_ID = re.compile(r"hf-(?:[a-z]+-)?[a-f0-9]{24}")


class Search(BaseModel):
    format: Literal["video", "auto", "gguf", "mlx", "whisper", "image", "lora", "embedding", "asr", "piper", "stems", "drawthings", "diffsinger"] = "gguf"
    query: str = Field(min_length=1, max_length=300)


class Weight(BaseModel):
    filename: str = Field(max_length=350, pattern=r"^(?:[a-zA-Z0-9_-][a-zA-Z0-9_.-]{0,70}/){0,3}[a-zA-Z0-9_-][a-zA-Z0-9_.-]{0,230}\.gguf$")
    size: int = Field(gt=0, le=2**42)
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")

    def download(self, source, target):
        return {"path": target, "size": self.size, "sha256": self.sha256,
                "url": f"{source}/{self.filename}"}


SHARD = re.compile(r"(.+)-(\d{5})-of-(\d{5})\.gguf$")


def projector_name(filename):
    return filename.rsplit("/", 1)[-1].lower().startswith("mmproj")


class Artifact(Weight):
    architecture: str | None = Field(default=None, max_length=80)
    # The first shard stays in the original fields for older single-file registries.
    shards: list[Weight] = Field(default_factory=list, max_length=127)
    repo: str
    revision: str = Field(pattern=r"^[a-f0-9]{40}$")
    projector: Weight | None = None
    license: str = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def check_parts(self):
        if projector_name(self.filename) or (self.projector and not projector_name(self.projector.filename)):
            raise ValueError("Invalid projector")
        match = SHARD.fullmatch(self.filename)
        if match:
            count = int(match[3])
            if count != len(self.shards) + 1 or any(
                part.filename != f"{match[1]}-{n:05}-of-{count:05}.gguf"
                for n, part in enumerate([self, *self.shards], 1)
            ):
                raise ValueError("Incomplete GGUF")
        elif self.shards:
            raise ValueError("Unexpected shards")
        return self

    def entry(self, base):
        if not REPO.fullmatch(self.repo):
            raise ValueError
        identity = f"{self.repo}/{self.revision}/{self.filename}/{self.sha256}"
        url = f"{HOST}/{self.repo}"
        source = f"{url}/resolve/{self.revision}"
        files = [self.download(source, "model.gguf")]
        if self.shards:
            count = len(self.shards) + 1
            files = [part.download(source, f"model-{n:05}-of-{count:05}.gguf")
                     for n, part in enumerate([self, *self.shards], 1)]
            identity += "".join("/" + part.sha256 for part in self.shards)
        if self.projector:
            identity += "/" + self.projector.sha256
            files.append(self.projector.download(source, "mmproj.gguf"))
        uid = "hf-" + hashlib.sha256(identity.encode()).hexdigest()[:24]
        return catalog._entry({
            "id": uid, "name": self.repo, "variant": self.filename,
            "architecture": self.architecture,
            "role": "chat", "format": "gguf", "backend": "llamacpp",
            "root": "models", "path": uid, "bundle": "optional",
            "requires": ["engine:llamacpp"], "platforms": sorted(catalog.PLATFORMS),
            "source": {"repo": self.repo, "revision": self.revision},
            "files": files, "vision": bool(self.projector),
            "license": {"id": self.license, "name": self.license,
                        "url": f"{url}/tree/{self.revision}", "requires_acceptance": True},
            "description": {"en": "Added from Hugging Face · not tried by Studio",
                            "de": "Von Hugging Face hinzugefügt · von Studio nicht ausprobiert"},
        }, base.hosts)


def fetch(path, *, raw=False, **params):
    from . import enterprise
    enterprise.require_online()
    try:
        with model_download.Peers(model_download.REMOTES) as peers, model_download.make_client() as client, client.stream(
            "GET", HOST + ("" if raw else "/api/models") + path, params=params, timeout=15, follow_redirects=False,
            extensions={"trace": peers.trace}
        ) as response:
            peers.add(model_download._peer_host(response))
            response.raise_for_status()
            data = bytearray()
            for chunk in response.iter_bytes():
                data.extend(chunk)
                if len(data) > (24_000_000 if raw else 4_000_000):
                    raise ValueError
            return bytes(data) if raw else json.loads(data)
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        if status in (401, 403, 404, 410):  # Hugging Face answers 401 for a name it does not know
            raise HTTPException(404, i18n.msg("hub.not_found")) from None
        if status == 429:
            raise HTTPException(429, i18n.msg("hub.rate_limit")) from None
        raise HTTPException(502, i18n.msg("hub.moved" if 300 <= status < 400 else "hub.no_answer")) from None
    except (httpx.HTTPError, OSError):
        raise HTTPException(502, i18n.msg("hub.offline")) from None
    except (ValueError, RecursionError):  # too large, not JSON or nested without end
        raise HTTPException(502, i18n.msg("hub.no_answer")) from None


i18n.register({"hub.registry_error": {
        "en": "Studio cannot read the list of models you added from Hugging Face, so nothing was changed. Put it back from a backup: Settings › Backup.",
        "de": "Studio kann die Liste der Modelle nicht lesen, die du von Hugging Face hinzugefügt hast. Es wurde nichts geändert. Hol sie aus einer Sicherung zurück: Einstellungen › Sicherung.",
    },
    "hub.revision_changed": {
    "en": "The model page changed since the search. Search again.",
    "de": "Die Modellseite hat sich seit der Suche geändert. Suche noch einmal."},
    "hub.invalid": {
    "en": "This is not a link to a model on Hugging Face. A link looks like this: https://huggingface.co/name/model",
    "de": "Das ist kein Link zu einem Modell auf Hugging Face. Ein Link sieht so aus: https://huggingface.co/name/modell"},
    "hub.not_found": {
    "en": "Hugging Face has no public model with this name. Check the name or the link.",
    "de": "Hugging Face hat kein öffentliches Modell mit diesem Namen. Prüfe den Namen oder den Link."},
    "hub.moved": {
    "en": "This model has a new name on Hugging Face. Search for it by name.",
    "de": "Dieses Modell heißt auf Hugging Face jetzt anders. Suche es über den Namen."},
    "hub.rate_limit": {
    "en": "Hugging Face accepts no more requests from you for now. Wait a few minutes and search again.",
    "de": "Hugging Face nimmt gerade keine weiteren Anfragen von dir an. Warte ein paar Minuten und suche noch einmal."},
    "hub.offline": {
    "en": "Studio cannot reach Hugging Face. Check the internet connection and search again.",
    "de": "Studio erreicht Hugging Face nicht. Prüfe die Internetverbindung und suche noch einmal."},
    "hub.no_answer": {
    "en": "Hugging Face did not give a usable answer. Try again later.",
    "de": "Hugging Face hat keine brauchbare Antwort gegeben. Versuche es später noch einmal."}})


def named_license(license_id, name):
    """`other` says nothing: add the name the author gives, but keep it recognizable as an own license."""
    if license_id.strip().lower() != "other" or not isinstance(name, str):
        return license_id
    name = " ".join(name.split())
    return f"other: {name}" if 1 <= len(name) <= 80 and name.isprintable() else license_id


def search(query, fmt="gguf", *, metadata=None):
    query = query.strip()
    if query.startswith(HOST + "/"):
        parts = urlsplit(query).path.strip("/").split("/")
        repo = "/".join(parts[:2])
        if not REPO.fullmatch(repo):
            raise HTTPException(422, i18n.msg("hub.invalid"))
        result = search(repo, fmt, metadata=metadata)
        if len(parts) >= 4 and parts[2] in ("blob", "resolve", "tree"):
            # Never silently install a different revision or a neighbouring quantization.
            revision = parts[3]
            selected = unquote("/".join(parts[4:]))

            def matches(artifact):
                if revision not in ("main", artifact.revision):
                    return False
                names = [artifact.filename]
                names.extend(part.filename for part in getattr(artifact, "parts", ()))
                names.extend(part.filename for part in getattr(artifact, "shards", ()))
                if getattr(artifact, "projector", None):
                    names.append(artifact.projector.filename)
                if parts[2] == "tree":
                    return not selected or any(n.startswith(selected+"/") for n in names)
                return selected in names

            found = result["files"]
            result["files"] = [f for f in found if matches(f)]
            if not result["files"] and not result.get("issue"):
                other = found and revision not in ("main", *(f.revision for f in found))
                result["issue"] = "revision" if other else "components"
        return result
    if not REPO.fullmatch(query):
        if not query or "/" in query:
            raise HTTPException(422, i18n.msg("hub.invalid"))
        filters = {"pipeline_tag": "automatic-speech-recognition"} if fmt == "whisper" else {}
        if fmt == "video":
            filters = {"pipeline_tag": "text-to-video"}
        if fmt == "image":
            filters = {"pipeline_tag": "text-to-image"}
        if fmt == "embedding":
            filters = {"pipeline_tag": "feature-extraction"}
        if fmt == "piper":
            filters = {"pipeline_tag": "text-to-speech"}
        model_filter = {"video": "draw-things", "diffsinger": "diffsinger", "drawthings": "draw-things", "piper": "sherpa-onnx", "stems": "onnx", "gguf": "gguf", "image": "gguf", "embedding": "gguf", "asr": "onnx", "lora": "lora"}.get(fmt, "mlx")
        rows = fetch("", search=query, limit=20, **({} if fmt == "auto" else {"filter": model_filter, **filters}))
        repos = [r["id"] for r in rows if isinstance(r, dict) and isinstance(r.get("id"), str) and REPO.fullmatch(r["id"])]
        if fmt == "image":
            repos = [r for r in IMAGE_PROFILES if query.casefold() in r.casefold()] + repos
        return {"repos": list(dict.fromkeys(repos)), "files": []}
    info = fetch("/" + query, blobs="true") if metadata is None else metadata
    files = []
    if isinstance(info, dict) and (info.get("private") or info.get("gated")):
        return {"repos": [], "files": [], "issue": "private"}
    if not isinstance(info, dict) or not isinstance(info.get("cardData"), dict):
        return {"repos": [], "files": [], "issue": "license"}
    siblings = info.get("siblings")
    if not isinstance(siblings, list) or not all(isinstance(s, dict) and isinstance(s.get("rfilename"), str)
                                                  and isinstance(s.get("lfs") or {}, dict) for s in siblings):
        return {"repos": [], "files": []}
    license_id = info["cardData"].get("license")
    if not isinstance(license_id, str) or not 1 <= len(license_id.strip()) <= 100:
        return {"repos": [], "files": [], "issue": "license"}
    license_id = named_license(license_id, info["cardData"].get("license_name"))
    if not isinstance(info.get("sha"), str) or not re.fullmatch("[a-f0-9]{40}", info["sha"]):
        return {"repos": [], "files": [], "issue": "components"}
    if fmt == "auto":
        names = {s["rfilename"] for s in siblings}
        pipeline = info.get("pipeline_tag")
        formats = []
        if any(n.endswith(".gguf") for n in names):
            if pipeline in ("text-to-image", "image-to-image") or query in IMAGE_PROFILES:
                formats.append("image")
            elif pipeline in ("feature-extraction", "sentence-similarity") or "embedding" in query.lower():
                formats.append("embedding")
            else:
                formats.extend(["image", "embedding", "gguf"])
        if "config.json" in names:
            formats.append("whisper" if "weights.safetensors" in names else "mlx")
        if any(n.endswith(".onnx") for n in names):
            formats.extend(["asr", "stems", "diffsinger"])
        if any(n.endswith(".tar.bz2") for n in names):
            formats.append("piper")
        if any(n.endswith(".ckpt") for n in names):
            formats.extend(["lora", "drawthings"])
        issue = "components" if formats else "format"
        for mode in formats:
            candidates = search(query, mode, metadata=info)
            files.extend(candidates["files"])
            issue = candidates.get("issue") or issue
            if mode in ("image", "embedding") and candidates["files"]:
                break
        return {"repos": [], "files": files, "issue": None if files else issue}
    if fmt in ("gguf", "mlx") and (query in IMAGE_PROFILES or info.get("pipeline_tag") not in
                                   (None, "text-generation", "image-text-to-text", "image-to-text")):
        return {"repos": [], "files": []}
    if fmt == "diffsinger":
        return {"repos": [], "files": singer_packages(query, info, license_id)}
    if fmt in ("drawthings", "video"):
        packages = draw_packages(query, info, license_id)
        if fmt == "video":
            base = catalog.load()
            packages = [p for p in packages if base.get(p.profile).role == "video"]
        return {"repos": [], "files": packages}
    if fmt in ("piper", "stems"):
        return {"repos": [], "files": audio_packages(query, info, license_id, fmt)}
    if fmt == "asr":
        return {"repos": [], "files": whisper_packs(query, info, license_id)}
    if fmt == "embedding":
        base = info["cardData"].get("base_model") or []
        base = [base] if isinstance(base, str) else base
        if not isinstance(base, list) or not any(
            isinstance(b, str) and re.fullmatch(r"Qwen/Qwen3-Embedding-(0\.6|4|8)B", b, re.I)
            for b in [query.removesuffix("-GGUF"), *base]
        ):
            return {"repos": [], "files": []}
    if fmt == "lora":
        base = info["cardData"].get("base_model", [])
        base = [base] if isinstance(base, str) else base
        if not isinstance(base, list) or "Qwen/Qwen-Image-2.1" not in base or "lora" not in (info.get("tags") or []):
            return {"repos": [], "files": []}
        for item in info.get("siblings", []):
            try:
                files.append(Adapter(filename=item["rfilename"], sha256=item["lfs"]["sha256"], size=item["size"],
                                     license=license_id, revision=info["sha"], repo=query, format="lora"))
            except (TypeError, KeyError, ValueError):
                continue
        return {"repos": [], "files": files}
    if fmt == "image":
        return {"repos": [], "files": image_variants(query, info, license_id)}
    if fmt in ("mlx", "whisper"):
        bundle = mlx_bundle(query, info, license_id, fmt)
        return {"repos": [], "files": [bundle] if bundle else []}
    projectors = []
    groups = {}
    for item in info.get("siblings", []):
        name = item.get("rfilename", "")
        if not isinstance(name, str) or re.search(r"-\d+-of-\d+", name) and not SHARD.fullmatch(name):
            continue
        try:
            weight = Weight(filename=name, size=item.get("size"), sha256=(item.get("lfs") or {}).get("sha256"))
            match = SHARD.fullmatch(name)
            if projector_name(name):
                if not match:
                    projectors.append(weight)
            elif match:
                groups.setdefault((match[1], match[3]), []).append(weight)
            else:
                files.append(Artifact(repo=query, revision=info["sha"], license=license_id, **weight.model_dump()))
        except (ValueError, KeyError, TypeError):
            continue
    for parts in groups.values():
        first, *rest = sorted(parts, key=lambda p: p.filename)
        try:
            files.append(Artifact(repo=query, revision=info["sha"], license=license_id,
                                  shards=rest, **first.model_dump()))
        except (ValueError, KeyError):
            continue
    gguf = info.get("gguf")
    arch = gguf.get("architecture") if isinstance(gguf, dict) else None
    if fmt == "gguf" and compatibility.not_chat(arch):
        # An image model, text encoder or embedding model: it loads in no chat
        return {"repos": [], "files": [], "issue": "not_chat"}
    if isinstance(arch, str) and re.fullmatch(r"[a-zA-Z0-9_.-]{1,80}", arch):
        for file in files:
            file.architecture = arch
    if fmt == "embedding":
        return {"repos": [], "files": [Embedding(**file.model_dump(), format="embedding") for file in files]}
    # Prefer projectors in the same subfolder, then those shared at the repository root.
    for file in list(files):
        folder = file.filename.rpartition("/")[0]
        local = [p for p in projectors if p.filename.rpartition("/")[0] == folder]
        for projector in local or [p for p in projectors if "/" not in p.filename]:
            if len(files) >= 512:
                break
            files.append(file.model_copy(update={"projector": projector}))
    return {"repos": [], "files": files}


def registry(settings):
    return settings.data_dir / "hub-models.json"


def rows(settings):
    """The saved registrations, id -> data.

    A damaged file is set aside and shows up in the app's notice about damaged files. The
    downloaded models stay: registering one again finds its files under the same id.
    """
    saved, aside = load_or_set_aside(registry(settings), lambda data: isinstance(data, dict), settings.broken_dir)
    if aside:
        log.error("hub-models.json was damaged and moved to %s", aside)
    return saved or {}


def usable(saved, base):
    """(entries, ids that do not fit this version of Studio)"""
    entries, unfit = [], []
    for key, item in saved.items():
        try:
            cls = {"diffsinger": SingerPack, "drawthings": NativePack, "piper": AudioPack, "stems": AudioPack, "image": ImageVariant, "lora": Adapter, "embedding": Embedding, "asr": WhisperPack}.get(item.get("format"), Bundle if "parts" in item else Artifact)
            entry = cls.model_validate(item).entry(base)
            if entry.id != key:
                raise ValueError("the id does not match the files")
            entries.append(entry)
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            log.warning("Community model %s cannot be used: %s", key, str(exc)[:300])
            unfit.append(key)
    return entries, unfit


def combined(settings):
    from . import enterprise
    base = catalog.load()
    if enterprise.managed():
        return base
    try:
        entries, _ = usable(rows(settings), base)
    except OSError:
        log.exception("hub-models.json could not be read")
        return base
    return replace(base, entries=base.entries + tuple(entries))


def unfit(settings):
    from . import enterprise
    if enterprise.managed():
        return []
    try:
        return usable(rows(settings), catalog.load())[1]
    except OSError:
        return []


def unlisted(settings, cat):
    """Ids of community models whose files are there, but which stand in no list any more.

    That happens when hub-models.json was damaged and set aside. Only names Studio makes itself count,
    and only folders that hold files: a canceled download leaves an empty one behind. A list that cannot
    be read right now says nothing about what is missing in it.
    """
    from . import enterprise
    if enterprise.managed() or settings.models_missing:
        return []
    try:
        saved = rows(settings)
        found = {p.name for p in settings.models_dir.iterdir()
                 if OWN_ID.fullmatch(p.name) and p.is_dir() and not p.is_symlink()
                 and any(f.is_file() and f.name not in enterprise.IGNORED for f in p.rglob("*"))}
        shared = settings.engine_models_dir
        if shared.is_dir():
            found |= {p.name.split(".ckpt")[0] for p in shared.glob("hf-lora-*.ckpt*") if not p.is_symlink()}
    except OSError:
        return []
    return sorted(uid for uid in found if OWN_ID.fullmatch(uid) and uid not in saved and cat.get(uid) is None)


def _save(manager, saved):
    write_json(registry(manager.settings), saved)
    manager.cat = combined(manager.settings)
    manager.unusable = unfit(manager.settings)
    engine = getattr(manager.studio, "engine", None)
    if hasattr(engine, "set_catalog"):
        engine.set_catalog(manager.cat)


def _rows_for_change(manager):
    try:
        return rows(manager.settings)
    except OSError as exc:
        raise HTTPException(409, i18n.msg("hub.registry_error")) from exc


def register_model(manager, artifact):
    entry = artifact.entry(manager.cat)
    _save(manager, _rows_for_change(manager) | {entry.id: artifact.model_dump()})
    return entry.id


def unregister_model(manager, key):
    """Take a community model off the list. False: it is not on it."""
    saved = _rows_for_change(manager)
    if saved.pop(key, None) is None:
        return False
    _save(manager, saved)
    return True


class Embedding(Artifact):
    format: Literal["embedding"]

    def entry(self, base):
        if self.projector:
            raise ValueError
        raw = copy.deepcopy(super().entry(base).raw)
        raw["id"] = raw["path"] = "hf-embed-" + raw["id"][3:]
        raw["role"] = "embedding"
        raw["memory_bytes"] = sum(f["size"] for f in raw["files"]) + 1024**3
        return catalog._entry(raw, base.hosts)


class SingerPart(Weight):
    filename: str = Field(pattern=r"^(?:acoustic|vocoder)/[a-zA-Z0-9][a-zA-Z0-9._-]{0,150}\.onnx$")


class SingerPack(BaseModel):
    format: Literal["diffsinger"]
    repo: str
    revision: str = Field(pattern=r"^[a-f0-9]{40}$")
    license: Literal["cc-by-nc-sa-4.0"]
    parts: list[SingerPart] = Field(min_length=2, max_length=2)
    filename: str
    size: int
    sha256: str

    def entry(self, base):
        template = base.get("diffsinger-toki-1.5")
        if not template or not REPO.fullmatch(self.repo) or self.size != template.size:
            raise ValueError
        raw = copy.deepcopy(template.raw)
        uid = "hf-singer-" + hashlib.sha256(f"{self.repo}/{self.revision}".encode()).hexdigest()[:24]
        source = f"{HOST}/{self.repo}/resolve/{self.revision}"
        for part, file in zip(self.parts, raw["files"], strict=True):
            if (part.sha256, part.size) != (file["sha256"], file["size"]):
                raise ValueError
            file["url"] = f"{source}/{part.filename}"
        raw.update(id=uid, path=uid, name="Hinase Toki · " + self.repo,
                   source={"repo": self.repo, "revision": self.revision})
        return catalog._entry(raw, base.hosts)


def singer_packages(repo, info, license_id):
    if license_id.lower() != "cc-by-nc-sa-4.0":
        return []
    template = catalog.load().get("diffsinger-toki-1.5")
    parts = []
    for file in template.files:
        row = next((r for r in info["siblings"] if (r.get("lfs") or {}).get("sha256") == file.sha256
                    and r.get("size") == file.size and r["rfilename"].startswith(file.path.split(".")[0]+"/")), None)
        if not row:
            return []
        try:
            parts.append(SingerPart(filename=row["rfilename"], size=file.size, sha256=file.sha256))
        except ValueError:
            return []
    return [SingerPack(format="diffsinger", repo=repo, revision=info["sha"], license=license_id.lower(),
                       parts=parts, filename=parts[0].filename, size=template.size, sha256=parts[0].sha256)]


class NativePack(Weight):
    filename: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.+-]{0,128}\.ckpt$")
    format: Literal["drawthings"]
    repo: str
    revision: str = Field(pattern=r"^[a-f0-9]{40}$")
    profile: str
    weight_size: int = Field(gt=0)
    license: str = Field(min_length=1, max_length=100)

    def entry(self, base):
        template = base.get(self.profile)
        index = -1 if template and template.role == "control" else 0
        if (not REPO.fullmatch(self.repo) or not template or template.retired or self.profile.startswith("hf-")
                or template.backend != "drawthings" or template.role not in ("image", "video", "control")
                or not (template.role in ("video", "control") or template.raw.get("workspace_profile"))
                or template.files[index].path != self.filename
                or self.weight_size != template.files[index].size or self.size != template.size
                or self.sha256 != template.files[index].sha256):
            raise ValueError
        raw = copy.deepcopy(template.raw)
        uid = "hf-dt-" + hashlib.sha256(f"{self.repo}/{self.revision}/{self.filename}".encode()).hexdigest()[:24]
        url = f"{HOST}/{self.repo}"
        raw["files"][index]["url"] = f"{url}/resolve/{self.revision}/{self.filename}"
        raw.update(id=uid, path=uid, name=self.repo, bundle="optional", variant=self.filename,
                   workspace_profile=template.raw.get("workspace_profile", "wan22-ti2v"),
                   source={"repo": self.repo, "revision": self.revision},
                   license={"id": self.license, "name": self.license, "url": f"{url}/tree/{self.revision}",
                            "requires_acceptance": True})
        if template.role == "control":
            raw.pop("workspace_profile", None)
            raw["license"] = copy.deepcopy(template.license)
        return catalog._entry(raw, base.hosts)


def draw_packages(repo, info, license_id):
    # The CLI resolves built-in samplers and auxiliaries by exact checkpoint identity.
    by_name = {s["rfilename"]: s for s in info["siblings"]}
    result = []
    for template in catalog.load().entries:
        if (template.backend != "drawthings" or template.retired or
                not (template.role in ("video", "control") or template.raw.get("workspace_profile"))):
            continue
        index = -1 if template.role == "control" else 0
        model = template.files[index]
        row = by_name.get(model.path)
        if (not row or row.get("size") != model.size or (row.get("lfs") or {}).get("sha256") != model.sha256
                or (license_id.lower() != template.license["name"].lower()
                    and not (template.role == "control" and license_id.lower() in ("openrail", "creativeml-openrail-m")))):
            continue
        result.append(NativePack(repo=repo, revision=info["sha"], profile=template.id, format="drawthings",
                                 filename=model.path, sha256=model.sha256, weight_size=model.size,
                                 size=template.size, license=license_id))
    return result


class AudioPart(Weight):
    filename: str = Field(pattern=r"^(vits-piper-[a-zA-Z0-9_-]{1,110}\.tar\.bz2|vocals\.onnx|accompaniment\.onnx)$")
    size: int = Field(gt=0, le=300 * 1024**2)


class AudioPack(BaseModel):
    repo: str
    revision: str = Field(pattern=r"^[a-f0-9]{40}$")
    format: Literal["piper", "stems"]
    filename: str
    license: str = Field(min_length=1, max_length=100)
    size: int = Field(gt=0)
    parts: list[AudioPart] = Field(min_length=1, max_length=2)

    def entry(self, base):
        names = [p.filename for p in self.parts]
        voice = self.format == "piper"
        if (not REPO.fullmatch(self.repo) or self.filename != names[0]
                or self.size != sum(p.size for p in self.parts)
                or (voice and (len(names) != 1 or not names[0].startswith("vits-piper-")))
                or (not voice and names != ["vocals.onnx", "accompaniment.onnx"])):
            raise ValueError
        url = f"{HOST}/{self.repo}"
        source = f"{url}/resolve/{self.revision}"
        uid = "hf-" + self.format + "-" + hashlib.sha256(f"{source}/{self.filename}".encode()).hexdigest()[:24]
        return catalog._entry({
            "id": uid, "name": self.repo, "variant": self.filename, "role": "tts" if voice else "music",
            "backend": "sherpa", "format": "onnx", "root": "models", "path": uid,
            "bundle": "optional", "requires": [], "platforms": sorted(catalog.PLATFORMS),
            "files": [part.download(source, part.filename) for part in self.parts],
            "memory_bytes": self.size * 3 + 512 * 1024**2,
            "source": {"repo": self.repo, "revision": self.revision},
            "license": {"id": self.license, "name": self.license, "url": f"{url}/tree/{self.revision}",
                        "requires_acceptance": True},
            "description": {"en": "Community audio package", "de": "Audio-Paket aus der Community"},
        }, base.hosts)


def audio_packages(repo, info, license_id, fmt):
    files = {}
    for row in info["siblings"]:
        try:
            part = AudioPart(filename=row["rfilename"], size=row["size"], sha256=row["lfs"]["sha256"])
            files[part.filename] = part
        except (ValueError, KeyError, TypeError):
            continue
    groups = []
    if fmt == "piper":
        groups = [[p] for p in files.values() if p.filename.startswith("vits-piper-")]
    elif {"vocals.onnx", "accompaniment.onnx"} <= files.keys():
        groups = [[files["vocals.onnx"], files["accompaniment.onnx"]]]
    return [AudioPack(repo=repo, revision=info["sha"], format=fmt, filename=g[0].filename,
                      license=license_id, size=sum(p.size for p in g), parts=g) for g in groups[:50]]


class WhisperPart(Weight):
    filename: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,80}-(?:(encoder|decoder)(\.int8)?\.onnx|tokens\.txt)$")


class WhisperPack(BaseModel):
    repo: str
    revision: str = Field(pattern=r"^[a-f0-9]{40}$")
    format: Literal["asr"]
    filename: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,80}-decoder(\.int8)?\.onnx$")
    license: str = Field(min_length=1, max_length=100)
    size: int = Field(gt=0)
    parts: list[WhisperPart] = Field(min_length=3, max_length=3)

    def entry(self, base):
        expected = [self.filename, self.filename.replace("-decoder.", "-encoder."),
                    self.filename.rsplit("-decoder.", 1)[0] + "-tokens.txt"]
        if not REPO.fullmatch(self.repo) or [p.filename for p in self.parts] != expected:
            raise ValueError
        url = f"{HOST}/{self.repo}"
        source = f"{url}/resolve/{self.revision}"
        uid = "hf-asr-" + hashlib.sha256(f"{source}/{self.filename}".encode()).hexdigest()[:24]
        return catalog._entry({
            "id": uid, "name": self.repo, "variant": self.filename, "role": "asr",
            "backend": "sherpa", "format": "onnx", "root": "models", "path": uid,
            "bundle": "optional", "requires": [], "platforms": sorted(catalog.PLATFORMS),
            "files": [part.download(source, part.filename) for part in self.parts],
            "memory_bytes": self.size * 3 + 512 * 1024**2,
            "source": {"repo": self.repo, "revision": self.revision},
            "license": {"id": self.license, "name": self.license, "url": f"{url}/tree/{self.revision}",
                        "requires_acceptance": True},
            "description": {"en": "Whisper CPU · untested community model",
                            "de": "Whisper CPU · ungeprüftes Community-Modell"},
        }, base.hosts)


def whisper_packs(repo, info, license_id):
    if "whisper" not in repo.lower() or "sherpa-onnx" not in repo.lower():
        return []
    rev = info.get("sha")
    if not isinstance(rev, str) or not re.fullmatch("[a-f0-9]{40}", rev):
        return []
    names = {i["rfilename"]: i for i in info.get("siblings", []) if isinstance(i, dict) and "rfilename" in i}
    packs = []
    decoders = [n for n in names if re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,80}-decoder(\.int8)?\.onnx", n)]
    for name in decoders[:50]:  # as in audio_packages: each one can cost a request more
        stem = name.rsplit("-decoder.", 1)[0]
        token = stem + "-tokens.txt"
        if ".int8." not in name and any(f"{stem}-{part}.weights" in names for part in ("encoder", "decoder")):
            continue  # the large models keep their weights in files beside these, and would not start without them
        try:
            parts = []
            for fn in (name, name.replace("-decoder.", "-encoder."), token):
                item = names[fn]
                size = item["size"]
                digest = (item.get("lfs") or {}).get("sha256")
                if not digest and fn == token and 0 < size < 4_000_000:
                    raw = fetch(f"/{repo}/raw/{rev}/{fn}", raw=True)
                    if len(raw) != size:
                        raise ValueError
                    digest = hashlib.sha256(raw).hexdigest()
                parts.append(WhisperPart(filename=fn, size=size, sha256=digest))
            packs.append(WhisperPack(repo=repo, revision=rev, license=license_id, format="asr",
                                     filename=name, parts=parts, size=sum(p.size for p in parts)))
        except (ValueError, KeyError, TypeError):
            continue
    return packs


class Part(Weight):
    filename: str = Field(pattern=r"^(config\.json|added_tokens\.json|chat_template\.json|chat_template\.jinja|preprocessor_config\.json|processor_config\.json|video_preprocessor_config\.json|vocab\.json|tokenizer\.json|tokenizer_config\.json|special_tokens_map\.json|generation_config\.json|model\.safetensors\.index\.json|model(-[0-9]{5}-of-[0-9]{5})?\.safetensors|weights\.safetensors|tokenizer\.model|merges\.txt)$")


class Bundle(BaseModel):
    architecture: str | None = Field(default=None, max_length=80)
    repo: str
    revision: str = Field(pattern=r"^[a-f0-9]{40}$")
    format: Literal["mlx", "whisper"]
    vision: bool = False
    parts: list[Part] = Field(min_length=2, max_length=80)
    license: str = Field(min_length=1, max_length=100)
    size: int = Field(gt=0)
    filename: Literal["MLX", "Whisper MLX"]

    def entry(self, base):
        if not REPO.fullmatch(self.repo):
            raise ValueError
        url = f"{HOST}/{self.repo}"
        source = f"{url}/resolve/{self.revision}"
        uid = "hf-" + hashlib.sha256(f"{source}/{self.format}".encode()).hexdigest()[:24]
        return catalog._entry({
            "id": uid, "name": self.repo, "variant": self.filename,
            "architecture": self.architecture,
            "role": "dictation" if self.format == "whisper" else "chat",
            "format": "mlx", "backend": "mlx", "vision": self.vision, "root": "models", "path": uid,
            "bundle": "optional", "platforms": ["macos-arm64"],
            "source": {"repo": self.repo, "revision": self.revision},
            "files": [part.download(source, part.filename) for part in self.parts],
            "license": {"id": self.license, "name": self.license,
                        "url": f"{url}/tree/{self.revision}", "requires_acceptance": True},
            "description": {"en": "Added from Hugging Face · not tried by Studio",
                            "de": "Von Hugging Face hinzugefügt · von Studio nicht ausprobiert"},
        }, base.hosts)


LAYERS = 1000  # the largest models have about 100


def too_many_layers(config):
    """MLX builds every layer the file names before it looks at the weights, and that in the server."""
    parts = [part for part in (config, config.get("text_config"), config.get("vision_config")) if isinstance(part, dict)]
    return (any(isinstance(part.get(key), (int, float)) and part[key] > LAYERS
                for part in parts for key in ("num_hidden_layers", "num_layers", "n_layers", "n_layer", "depth"))
            or any(isinstance(part.get(key), (str, list)) and len(part[key]) > LAYERS  # one sign or word for each layer
                   for part in parts for key in ("hybrid_override_pattern", "layers_block_type", "layer_types", "block_types")))


def mlx_bundle(repo, info, license_id, fmt):
    revision = info.get("sha", "")
    if not isinstance(revision, str) or not re.fullmatch("[a-f0-9]{40}", revision):
        return None
    siblings = {item["rfilename"]: item for item in info.get("siblings", []) if "rfilename" in item}
    whisper = fmt == "whisper"
    required = {"config.json", "weights.safetensors"} if whisper else {"config.json", "tokenizer.json"}  # tokenizer_check.py needs it
    if not required.issubset(siblings):
        return None
    names = set(required)
    if not whisper:
        names.update({"tokenizer_config.json", "special_tokens_map.json", "generation_config.json", "chat_template.jinja", "merges.txt", "vocab.json"} & siblings.keys())
        if "model.safetensors" in siblings:
            names.add("model.safetensors")
        elif "model.safetensors.index.json" in siblings:
            names.add("model.safetensors.index.json")
            names.update(n for n in siblings if re.fullmatch(r"model-\d{5}-of-\d{5}\.safetensors", n))
        else:
            return None
    if len(names) > 80:
        return None
    parts = []
    vision = False
    architecture = None
    fingerprints = None
    # Existing Qwen 3.5 processors come from the bundled models.
    processor_files = {"preprocessor_config.json", "processor_config.json",
                       "video_preprocessor_config.json", "vocab.json", "chat_template.jinja"}
    pending = sorted(names, reverse=True)
    while pending:
        name = pending.pop()
        if any(part.filename == name for part in parts):
            continue
        item = siblings[name]
        size = item.get("size")
        if not isinstance(size, int) or size <= 0:
            return None
        digest = (item.get("lfs") or {}).get("sha256")
        if not digest or name in ("config.json", "tokenizer_config.json", "model.safetensors.index.json"):
            if not name.endswith((".json", ".jinja", ".txt", ".model")) or size > 24_000_000:
                return None
            raw = fetch(f"/{repo}/raw/{revision}/{name}", raw=True)
            if len(raw) != size:
                return None
            digest = hashlib.sha256(raw).hexdigest()
            if name in ("config.json", "tokenizer_config.json", "model.safetensors.index.json"):
                try:
                    config = json.loads(raw)
                except (ValueError, RecursionError):
                    return None
                if not isinstance(config, dict) or too_many_layers(config):
                    return None
                if compatibility.foreign_code(config) if name == "config.json" else any(k in config for k in ("auto_map", "model_file")):
                    return None
                if name == "config.json":
                    architecture = "Whisper" if whisper else config.get("model_type")
                    if "vision_config" in config:
                        family = config.get("model_type")
                        if not isinstance(family, str):
                            return None
                        if family not in ("qwen3_5", "qwen3_5_moe"):
                            fingerprints = catalog.load().mlx_processors.get(family)
                            if not fingerprints:
                                return None
                            processor_files = set(fingerprints)
                        if (whisper or not isinstance(config["vision_config"], dict)
                                or not processor_files.issubset(siblings) or "tokenizer_config.json" not in names):
                            return None
                        vision = True
                        pending.extend(sorted(processor_files))
                    if whisper and not {"n_mels", "n_audio_ctx", "n_text_ctx"}.issubset(config):
                        return None
                    if not whisper and (not isinstance(config.get("model_type"), str)
                                        or not re.fullmatch("[a-zA-Z0-9_]{1,70}", config["model_type"])
                                        or ("quantization" not in config and "mlx" not in (info.get("tags") or []))):
                        return None
                if name.endswith(".index.json"):
                    mapping = config.get("weight_map")
                    if not isinstance(mapping, dict) or not mapping or not all(isinstance(v, str) for v in mapping.values()) or set(mapping.values()) != {
                        n for n in names if n.endswith(".safetensors")
                    }:
                        return None
        try:
            parts.append(Part(filename=name, size=size, sha256=digest))
        except ValueError:
            return None
    if vision:
        expected = processor_files | {"tokenizer_config.json"}
        selected = {part.filename: part.sha256 for part in parts if part.filename in expected}
        if fingerprints is not None:
            if selected != fingerprints:
                return None
        elif not any(selected == {f.path: f.sha256 for f in entry.files if f.path in expected}
                     for entry in catalog.load().entries if entry.vision and entry.backend == "mlx"):
            return None
    if len(parts) > 80:
        return None
    return Bundle(architecture=architecture, repo=repo, revision=revision, format=fmt, parts=parts, license=license_id, vision=vision,
                  size=sum(part.size for part in parts), filename="Whisper MLX" if whisper else "MLX")


# These profiles have one diffusion weight for both presets. Reuse their pinned encoders and VAE.
IMAGE_PROFILES = {
    "leejet/Z-Image-Turbo-GGUF": ("z-image-turbo-sdcpp", "z_image_turbo-"),
    "leejet/FLUX.2-klein-4B-GGUF": ("flux.2-klein-4b-sdcpp", "flux-2-klein-4b-"),
}


IMAGE_BASES = {
    "Tongyi-MAI/Z-Image-Turbo": "leejet/Z-Image-Turbo-GGUF",
    "black-forest-labs/FLUX.2-klein-4B": "leejet/FLUX.2-klein-4B-GGUF",
}


def image_weight(name, prefix):
    stem = r"[-_.]".join(re.split(r"[-_.]", prefix.rstrip("-")))
    return re.fullmatch(stem + r"[-_.](?:[IQF][A-Za-z0-9_]+|BF16)\.gguf", name, re.I)


class ImageVariant(Artifact):
    profile: str | None = None
    format: Literal["image"]
    weight_size: int = Field(gt=0)

    def entry(self, base):
        profile = self.profile or self.repo
        if not REPO.fullmatch(self.repo) or profile not in IMAGE_PROFILES:
            raise ValueError
        template, prefix = IMAGE_PROFILES[profile]
        if not image_weight(self.filename, prefix) or self.projector or self.shards:
            raise ValueError
        original = base.get(template)
        raw = copy.deepcopy(original.raw)
        uid = "hf-image-" + hashlib.sha256(f"{self.repo}/{self.revision}/{self.filename}".encode()).hexdigest()[:24]
        url = f"{HOST}/{self.repo}"
        weight = Weight(filename=self.filename, size=self.weight_size, sha256=self.sha256)
        raw["files"][0] = weight.download(f"{url}/resolve/{self.revision}", self.filename)
        for preset in raw["sdcpp"]["presets"].values():
            preset["diffusion_model"] = self.filename
        delta = self.weight_size - original.files[0].size
        for key in ("memory_bytes", "vram_bytes"):
            if raw.get(key):
                raw[key] += max(delta, 0)
        raw.update(id=uid, path=uid, variant=self.filename, bundle="optional",
                   source={"repo": self.repo, "revision": self.revision},
                   description={"de": "Community-Variante · ungeprüft", "en": "Community variant · untested"},
                   license={"id": self.license, "name": self.license, "url": f"{url}/tree/{self.revision}",
                            "requires_acceptance": True})
        return catalog._entry(raw, base.hosts)


def image_variants(repo, info, license_id):
    profile = repo
    if repo not in IMAGE_PROFILES:
        family = info["cardData"].get("base_model")
        if isinstance(family, list) and len(family) == 1:
            family = family[0]
        if (not isinstance(family, str) or family not in IMAGE_BASES
                or info.get("pipeline_tag") not in (None, "text-to-image", "image-to-image")
                or "lora" in (info.get("tags") or [])):
            return []
        profile = IMAGE_BASES[family]
    template, prefix = IMAGE_PROFILES[profile]
    original = catalog.load().get(template)
    extras = original.size - original.files[0].size
    variants = []
    for item in info.get("siblings", []):
        name = item.get("rfilename", "")
        if not image_weight(name, prefix) or (repo == profile and name == original.files[0].path):
            continue
        try:
            variants.append(ImageVariant(repo=repo, profile=profile if repo != profile else None, revision=info["sha"], filename=name, format="image",
                                         size=item["size"] + extras, weight_size=item["size"],
                                         sha256=item["lfs"]["sha256"], license=license_id))
        except (ValueError, KeyError, TypeError):
            continue
    return variants


class Adapter(Weight):
    format: Literal["lora"]
    repo: str
    revision: str = Field(pattern=r"^[a-f0-9]{40}$")
    filename: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,135}\.ckpt$")
    license: str = Field(min_length=1, max_length=100)

    def entry(self, base):
        if not REPO.fullmatch(self.repo):
            raise ValueError
        url = f"{HOST}/{self.repo}"
        source = f"{url}/resolve/{self.revision}"
        uid = "hf-lora-" + hashlib.sha256(f"{source}/{self.filename}".encode()).hexdigest()[:24]
        return catalog._entry({
            "id": uid, "name": self.repo, "variant": self.filename, "role": "lora",
            "backend": "drawthings", "format": "drawthings", "root": "models", "path": "drawthings",
            "bundle": "optional", "requires": ["engine:drawthings"], "platforms": ["macos-arm64"],
            "files": [self.download(source, uid + ".ckpt")],
            "source": {"repo": self.repo, "revision": self.revision},
            "license": {"id": self.license, "name": self.license, "url": f"{url}/tree/{self.revision}",
                        "requires_acceptance": True},
            "description": {"en": "Qwen Image 2.1 LoRA · needs the Draw Things format. Not tried by Studio.",
                            "de": "Qwen Image 2.1 LoRA · braucht das Draw-Things-Format. Von Studio nicht ausprobiert."},
        }, base.hosts)
