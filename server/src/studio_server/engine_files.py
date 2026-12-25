"""llama.cpp and stable-diffusion.cpp start only with the files that Studio unpacked.

The catalog knows the checksum of a release archive, not of the programs in it, and the archive is deleted
after unpacking. So Studio notes the checksum of every unpacked file right after the install. The list lies
outside the Studio folder (`platform_support.supervisor_dir`): a server that is locked in Offline can write to
the Studio folder, but must not choose which program Standard starts later without the lock.

Enterprise keeps the archives and compares with them (`enterprise.verify_engine`). Draw Things is a single
program with its checksum in `engine.py`; the checksum of another version that the person released
(`engine_check.py`) is in the same list. A program the person named (STUDIO_LLAMA_SERVER, STUDIO_SDCPP_BIN)
outside the engine folder is their own choice.
"""
import hashlib
import json
import logging
import os
import tempfile
import threading
from pathlib import Path

from . import enterprise, i18n, model_download, platform_support
from .storage import write_json

log = logging.getLogger("studio.engine_files")
FAMILIES = ("llama.cpp", "sd.cpp")
IGNORED = (".DS_Store",)  # the Finder leaves it in every folder it shows

i18n.register({
    "engine_files.changed": {
        "en": "Studio did not start the engine {name}: its files are not the ones Studio installed. "
              "In the Standard mode, move the engine to the Trash under Models and download it again.",
        "de": "Studio hat die Engine {name} nicht gestartet: Ihre Dateien sind nicht die, die Studio installiert hat. "
              "Leg die Engine im Modus Standard unter Modelle in den Papierkorb und lade sie neu.",
    },
})

_lock = threading.RLock()
_seen = {}  # path -> (identity, checksum): a file nobody touched is read once per server start
_unsaved = {}  # the list of this run while the real one cannot be written


def _locked():
    return os.environ.get("STUDIO_MODE") == "offline"


def _list_file():
    return platform_support.supervisor_dir() / "engines.json"


def _load():
    """{"roots": [engine folder], "builds": {folder: {file: checksum}}, "released": {engine folder: {version: checksum}}}.

    A damaged list approves nothing."""
    if _unsaved:
        return _unsaved
    try:
        data = json.loads(_list_file().read_text(encoding="utf-8"))
        if isinstance(data["roots"], list) and isinstance(data["builds"], dict) and isinstance(data["released"], dict):
            return data
    except FileNotFoundError:
        return _empty()
    except (ValueError, KeyError, TypeError, RecursionError):
        pass
    log.error("%s is damaged: engines have to be installed again", _list_file().name)
    return None


def _empty(*roots):
    return {"roots": [*roots], "builds": {}, "released": {}}


def _load_or_empty():
    try:
        return _load()
    except OSError:
        return _empty()


def _save(data):
    if _locked():  # the lock forbids it, and what a locked server installs must not count outside
        _unsaved.update(data)
        return
    try:
        platform_support.supervisor_dir().mkdir(mode=0o700, parents=True, exist_ok=True)
        write_json(_list_file(), data, mode=0o600)
        _unsaved.clear()
    except OSError as exc:
        _unsaved.update(data)
        log.warning("The list of engine files cannot be written (%s): a change is noticed only until Studio ends", exc)


def _checksum(path):
    info = path.stat()
    identity = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, platform_support.change_time(path))
    known = _seen.get(path)
    if known and identity[-1] is not None and known[0] == identity:
        return known[1]
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    _seen[path] = (identity, digest)
    return digest


def _contents(folder):
    """Every file below `folder` with its checksum, every link with its target. ValueError: something else."""
    if folder.is_symlink():
        raise ValueError(folder.name)
    found, inside = {}, folder.resolve()
    for item in folder.rglob("*"):
        name = item.relative_to(folder).as_posix()
        if item.is_symlink():
            if not item.resolve().is_relative_to(inside):
                raise ValueError(name)
            found[name] = "-> " + Path(os.readlink(item)).as_posix()
        elif item.is_file():
            if item.name not in IGNORED:
                found[name] = _checksum(item)
        elif not item.is_dir():
            raise ValueError(name)
    return found


def _released(folder, entries, dirs):
    """What the release archives of this build unpack to, if they are still there and unchanged. Else None."""
    for entry in entries:
        if (not entry.is_archive or dirs.install_dir(entry) != folder
                or not model_download.archive_installed(entry, dirs)):
            continue
        archives = [(part, dirs.target(entry, part)) for part in entry.files]
        if not all(path.is_file() and _checksum(path) == part.sha256 for part, path in archives):
            continue
        with tempfile.TemporaryDirectory(dir=folder.parent, prefix=".check-") as temp:
            for part, path in archives:
                model_download.unpack(path, part.unpack, Path(temp))
            marker = folder / model_download.VARIANT_MARKER
            return _contents(Path(temp)) | ({marker.name: _checksum(marker)} if marker.is_file() else {})
    return None


def adopt(engine_root, entries=(), dirs=None):
    """Once for each engine folder: note the builds that are already there.

    An installation from before this list has nothing to compare with. The first list shows changes from then on;
    it does not prove that nobody changed the files earlier. Afterwards only an install adds a build, so one that
    appears by itself is refused. A locked server never writes the list.
    """
    if enterprise.managed() or _locked():
        return
    root = os.path.abspath(engine_root)
    with _lock:
        data = _load_or_empty()
        if data is None or root in data["roots"]:
            return
        builds = {}
        for base in (Path(root, family) for family in FAMILIES):
            for folder in sorted(base.glob("*")):
                if folder.name.startswith(".") or folder.is_symlink() or not folder.is_dir():
                    continue
                try:
                    builds[str(folder)] = (_released(folder, entries, dirs) if dirs else None) or _contents(folder)
                except (OSError, ValueError, model_download.DownloadError) as exc:
                    log.warning("Engine %s %s could not be noted (%s)", base.name, folder.name, type(exc).__name__)
        log.info("Noted the files of %s installed engine builds for the first time", len(builds))
        _save({"roots": [*data["roots"], root], "builds": {**data["builds"], **builds},
               "released": {**data["released"], root: _listed(root)}})


def _listed(root):
    """The released versions of Draw Things in the engine folder itself, where a locked server can write."""
    from .engine import ENGINE_VERSION, listed_sha256, read_releases

    found = {version: listed_sha256(root, version) for version in read_releases(root) if version != ENGINE_VERSION}
    return {version: checksum for version, checksum in found.items() if checksum}


def released_sha256(engine_root, version):
    """The checksum of a version of Draw Things that the person released. None: not released."""
    from .engine import listed_sha256

    root = os.path.abspath(engine_root)
    with _lock:
        data = _load_or_empty() or _empty(root)
        if enterprise.managed() or root not in data["roots"]:  # `adopt` takes it over at the first start
            return listed_sha256(root, version)
        noted = data["released"].get(root)
        return noted.get(version) if isinstance(noted, dict) else None


def release(engine_root, version, checksum):
    root = os.path.abspath(engine_root)
    adopt(root)
    with _lock:
        data = _load_or_empty() or _empty(root)
        _save({**data, "released": {**data["released"], root: {**data["released"].get(root, {}), version: checksum}}})


def install(installer, entry):
    """`Installer.install`. Notes the files of an engine that was unpacked just now from its checked archive."""
    if not entry.is_archive or enterprise.managed():
        return installer.install(entry)
    folder = Path(os.path.abspath(installer.dirs.install_dir(entry)))
    if model_download.archive_installed(entry, installer.dirs):
        return installer.install(entry)  # nothing is unpacked, so nothing new is known about these files
    adopt(installer.dirs.engine_root)
    done = installer.install(entry)
    with _lock:
        data = _load_or_empty() or _empty(os.path.abspath(installer.dirs.engine_root))
        _save({**data, "builds": {**data["builds"], str(folder): _contents(folder)}})
    return done


def _build(binary, root):
    """The build folder `binary` belongs to, None if it is a program from another place."""
    for path, base in ((os.path.abspath(binary), root), (os.path.realpath(binary), os.path.realpath(root))):
        parts = Path(path).relative_to(base).parts if Path(path).is_relative_to(base) else ()
        if len(parts) > 2 and parts[0] in FAMILIES:
            folder = Path(root, *parts[:2])
            if parts[1] == "current" and folder.is_symlink():
                # The link beside the builds. One that leads to another place is in no list and gets refused.
                target = os.readlink(folder)
                return folder if Path(target).name != target else folder.with_name(target)
            return folder
    return None


def verify(binary):
    """Raise PermissionError unless the engine of `binary` is unchanged since its install."""
    if enterprise.managed():
        enterprise.verify_engine(binary)
        return
    from . import config

    root = os.path.abspath(config.load_settings().engine_root)
    folder = _build(binary, root)
    if folder is None:
        return
    with _lock:
        adopt(root)
        data = _load_or_empty() or _empty(root)
        if _locked() and root not in data["roots"]:
            # Not written yet, or the lock hides it. The lock holds whatever this program does.
            log.warning("There is no list of engine files here: the engine starts unchecked, but locked")
            return
        noted = data["builds"].get(str(folder))
        try:
            same = noted is not None and noted == _contents(folder)
        except (OSError, ValueError):
            same = False
    if not same:
        log.error("Engine %s %s is not the one Studio installed: not started", folder.parent.name, folder.name)
        raise PermissionError(i18n.msg("engine_files.changed", name=f"{folder.parent.name} {folder.name}"))
