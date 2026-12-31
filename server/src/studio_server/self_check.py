"""Self-check ("Check Studio"): looks at the installation and repairs what it can.

`GET /api/self-check` looks at everything below and changes nothing. `POST /api/self-check/fix`
runs one repair; it looks again first, so a repair never works on something that is not there any
more. Every repair is a function Studio already has (download again, resume, check files, continue the
queue …). Nothing here uses the network by itself: a download starts only with the click on its own
button, and never in the Offline and Enterprise modes, which have their own way for models.

- `harmless`: "Fix all" may run it: it deletes nothing, downloads nothing and undoes no decision.
- `open`: the interface opens the page where a person decides (Models, backups, folders …).
- `steps`: what to do when Studio cannot repair it itself.

The report carries names of models and folders of Studio, never a chat, a prompt, a file name of the
person or a path outside of Studio.
"""

from __future__ import annotations

import asyncio
import logging
import os
import stat
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from fastapi import HTTPException
from pydantic import BaseModel, Field

from . import catalog as catalog_mod
from . import enterprise, i18n, platform_support
from .i18n import msg
from .model_download import ENGINE_BINARIES, current_build, remaining_bytes
from .models import ModelError, fmt_bytes
from .storage import now_iso, set_aside_view

log = logging.getLogger("studio.self_check")

PREFIX = "/api/self-check"
PROBLEM = "problem"
HINT = "hint"
MAX_FILES = 50_000
#: Below this multiple of the reserve the disk is worth a word before it stops anything.
DISK_SOON = 3

i18n.register({
    "check.name.program": {"en": "Studio itself", "de": "Studio selbst"},
    "check.name.folders": {"en": "Studio's folders", "de": "Studios Ordner"},
    "check.name.private": {"en": "Private files", "de": "Private Dateien"},
    "check.name.damaged": {"en": "Saved chats and settings", "de": "Gespeicherte Chats und Einstellungen"},
    "check.name.models": {"en": "Model files", "de": "Modelldateien"},
    "check.name.engines": {"en": "Engines", "de": "Engines"},
    "check.name.chat": {"en": "Chat model", "de": "Chatmodell"},
    "check.name.disk": {"en": "Free space", "de": "Freier Speicherplatz"},
    "check.name.queue": {"en": "Image queue", "de": "Bild-Warteschlange"},
    "check.name.knowledge": {"en": "Knowledge folders", "de": "Wissensordner"},
    "check.name.speech": {"en": "Dictation and image descriptions", "de": "Diktat und Bildbeschreibungen"},
    "check.name.backup": {"en": "Backup", "de": "Sicherung"},

    "check.failed": {"en": "This part could not be checked", "de": "Dieser Teil ließ sich nicht prüfen"},
    "check.failed.detail": {
        "en": "The reason stands in the log. The other parts were checked.",
        "de": "Der Grund steht im Protokoll. Die anderen Teile wurden geprüft.",
    },
    "check.gone": {
        "en": "This is no longer the case, so there is nothing to repair.",
        "de": "Das trifft nicht mehr zu, es gibt also nichts zu reparieren.",
    },
    "check.failed_fix": {"en": "The repair did not work: {reason}", "de": "Die Reparatur hat nicht geklappt: {reason}"},

    "check.restarts.one": {
        "en": "A part of Studio restarted once after an error",
        "de": "Ein Teil von Studio ist nach einem Fehler einmal neu gestartet",
    },
    "check.restarts": {
        "en": "A part of Studio restarted {count} times after errors",
        "de": "Ein Teil von Studio ist nach Fehlern {count}-mal neu gestartet",
    },
    "check.restarts.detail": {
        "en": "Studio repaired this itself and goes on working.",
        "de": "Studio hat das selbst behoben und arbeitet weiter.",
    },
    "check.restarts.steps": {
        "en": "If it keeps happening, quit Studio and start it again.",
        "de": "Wenn es immer wieder passiert, beende Studio und starte es neu.",
    },
    "check.update_waits": {"en": "An update waits for the restart of Studio", "de": "Ein Update wartet auf den Neustart von Studio"},
    "check.update_waits.steps": {
        "en": "Restart Studio under Settings, About & updates.",
        "de": "Starte Studio neu: Einstellungen, Über & Updates.",
    },

    "check.not_writable": {"en": "Studio cannot save in the folder “{folder}”", "de": "Studio kann im Ordner „{folder}“ nicht speichern"},
    "check.not_writable.detail": {
        "en": "New content of this folder would be lost.",
        "de": "Neue Inhalte dieses Ordners gingen verloren.",
    },
    "check.not_writable.steps": {
        "en": "Check in the file manager whether your account may write there, and whether the drive is connected and not write-protected. Then check again.",
        "de": "Prüfe in der Dateiverwaltung, ob dein Konto dort schreiben darf und ob das Laufwerk angeschlossen und nicht schreibgeschützt ist. Prüfe danach noch einmal.",
    },
    "check.drive": {"en": "The drive with the models is not connected", "de": "Das Laufwerk mit den Modellen ist nicht angeschlossen"},
    "check.drive.steps": {
        "en": "Connect it. Studio notices it by itself and goes on.",
        "de": "Schließ es an. Studio merkt das von selbst und macht weiter.",
    },

    "check.readable.one": {
        "en": "One file with private content can be read by other accounts on this computer",
        "de": "Eine Datei mit privatem Inhalt können andere Konten dieses Computers lesen",
    },
    "check.readable": {
        "en": "{count} files with private content can be read by other accounts on this computer",
        "de": "{count} Dateien mit privatem Inhalt können andere Konten dieses Computers lesen",
    },
    "check.readable.detail": {
        "en": "Chats and settings should be readable only by your account. This happens, for example, after copying the folder.",
        "de": "Chats und Einstellungen soll nur dein Konto lesen können. So etwas passiert zum Beispiel beim Kopieren des Ordners.",
    },
    "check.readable.fix": {"en": "Make them private", "de": "Wieder privat machen"},

    "check.open_folder": {
        "en": "Other accounts on this computer can read Studio's folder",
        "de": "Andere Konten dieses Computers können Studios Ordner lesen",
    },
    "check.open_folder.detail": {
        "en": "Windows lets every account read “{folder}”, with your chats, settings and stored keys. That is usual for a folder outside your user folder.",
        "de": "Windows lässt jedes Konto „{folder}“ lesen, mit deinen Chats, Einstellungen und gespeicherten Schlüsseln. Bei Ordnern außerhalb deines Benutzerordners ist das üblich.",
    },
    "check.open_folder.steps": {
        "en": "If nobody else has an account here, you need not do anything. Otherwise open the properties of Studio's folder in Explorer, then Security and Advanced. Disable inheritance and convert the entries, add your own account with full control, and only then remove “Users”, “Authenticated Users” and “Everyone”.",
        "de": "Wenn hier niemand sonst ein Konto hat, musst du nichts tun. Sonst öffne im Explorer die Eigenschaften von Studios Ordner, dann Sicherheit und Erweitert. Deaktiviere die Vererbung und wandle die Einträge um, füg dein eigenes Konto mit Vollzugriff hinzu und entferne erst danach „Benutzer“, „Authentifizierte Benutzer“ und „Jeder“.",
    },

    "check.broken_chats.one": {
        "en": "One chat file is damaged",
        "de": "Eine Chat-Datei ist beschädigt",
    },
    "check.broken_chats": {
        "en": "{count} chat files are damaged",
        "de": "{count} Chat-Dateien sind beschädigt",
    },
    "check.broken_chats.detail": {
        "en": "Studio changed nothing about them and keeps a copy in {folder}. The other chats are not affected.",
        "de": "Studio hat nichts daran geändert und hält eine Kopie in {folder}. Die anderen Chats sind nicht betroffen.",
    },
    "check.broken_files.one": {
        "en": "One saved file could not be read and was set aside",
        "de": "Eine gespeicherte Datei ließ sich nicht lesen und liegt jetzt beiseite",
    },
    "check.broken_files": {
        "en": "{count} saved files could not be read and were set aside",
        "de": "{count} gespeicherte Dateien ließen sich nicht lesen und liegen jetzt beiseite",
    },
    "check.broken_files.detail": {
        "en": "Studio began a new one so that it could start: {names}. The old one is in {folder}.",
        "de": "Damit Studio starten konnte, hat es neu angefangen: {names}. Die alte liegt in {folder}.",
    },
    "check.open_backups": {"en": "Get it from a backup", "de": "Aus einer Sicherung holen"},
    "check.broken.steps": {
        "en": "If you have a backup, you can restore the content from it. This notice disappears by itself after two weeks.",
        "de": "Wenn du eine Sicherung hast, kannst du den Inhalt daraus zurückholen. Dieser Hinweis verschwindet nach zwei Wochen von selbst.",
    },

    "check.model_changed": {"en": "“{name}” is damaged", "de": "„{name}“ ist beschädigt"},
    "check.model_changed.detail": {
        "en": "At least one file differs from the original or is missing. Answers and images can be wrong, or the model does not start.",
        "de": "Mindestens eine Datei weicht vom Original ab oder fehlt. Antworten und Bilder können falsch sein, oder das Modell startet nicht.",
    },
    "check.model_changed.steps": {
        "en": "Studio no longer offers this model, so it cannot fetch it again. Remove it on the Models page and choose another one.",
        "de": "Studio bietet dieses Modell nicht mehr an und kann es deshalb nicht neu holen. Entferne es auf der Seite Modelle und wähle ein anderes.",
    },
    "check.model_again": {"en": "Download again ({size})", "de": "Neu herunterladen ({size})"},
    "check.model_half": {"en": "The download of “{name}” is not finished", "de": "Der Download von „{name}“ ist nicht fertig"},
    "check.model_half.detail": {"en": "{done} of {total} are here.", "de": "{done} von {total} sind da."},
    "check.model_resume": {"en": "Finish the download ({size})", "de": "Download beenden ({size})"},
    "check.model_clean": {"en": "Delete the half download", "de": "Halben Download löschen"},
    "check.model_clean.ask": {
        "en": "Delete the {done} of “{name}” that are here? You can download the model again later.",
        "de": "Die {done} von „{name}“ löschen, die schon da sind? Du kannst das Modell später neu herunterladen.",
    },
    "check.model_unchecked": {"en": "“{name}” has not been checked yet", "de": "„{name}“ wurde noch nicht geprüft"},
    "check.model_unchecked.detail": {
        "en": "Studio compares the files with the checksums of the original. That takes a few minutes for a large model and stays on this computer.",
        "de": "Studio vergleicht die Dateien mit den Prüfsummen des Originals. Bei einem großen Modell dauert das ein paar Minuten, und es bleibt auf diesem Computer.",
    },
    "check.model_verify": {"en": "Check files", "de": "Dateien prüfen"},
    "check.model_offline": {
        "en": "In this mode Studio downloads nothing. Add the model on the Models page, or switch to the standard mode for the download.",
        "de": "In diesem Modus lädt Studio nichts herunter. Füge das Modell auf der Seite Modelle hinzu oder wechsle für den Download in den Standardmodus.",
    },
    "check.unlisted.one": {
        "en": "Files of one model are no longer in the list",
        "de": "Dateien eines Modells stehen nicht mehr in der Liste",
    },
    "check.unlisted": {
        "en": "Files of {count} models are no longer in the list",
        "de": "Dateien von {count} Modellen stehen nicht mehr in der Liste",
    },
    "check.unlisted.detail": {"en": "They take up {size}.", "de": "Sie belegen {size}."},
    "check.open_models": {"en": "Open Models", "de": "Modelle öffnen"},

    "check.engine_old": {"en": "{name} is older than this version of Studio expects", "de": "{name} ist älter, als diese Studio-Version erwartet"},
    "check.engine_old.detail": {
        "en": "In use: {used}. Tested with this version: {wanted}. New models may not start with the old one.",
        "de": "In Benutzung: {used}. Mit dieser Version getestet: {wanted}. Neue Modelle starten mit der alten vielleicht nicht.",
    },
    "check.engine_new": {"en": "Download {wanted} ({size})", "de": "{wanted} herunterladen ({size})"},
    "check.engine_missing": {"en": "The program that runs the chat model is missing", "de": "Das Programm fehlt, das das Chatmodell ausführt"},
    "check.image_engine": {"en": "The image engine is not ready", "de": "Die Bild-Engine ist nicht bereit"},

    "check.no_chat": {"en": "No chat model is installed", "de": "Es ist kein Chatmodell installiert"},
    "check.no_chat.detail": {
        "en": "Without one Studio cannot answer. The Models page recommends one for this computer.",
        "de": "Ohne eins kann Studio nicht antworten. Die Seite Modelle empfiehlt eins für diesen Computer.",
    },
    "check.chat_large": {"en": "“{name}” is too large for this computer", "de": "„{name}“ ist zu groß für diesen Computer"},
    "check.chat_tight": {"en": "“{name}” needs almost all of the memory", "de": "„{name}“ braucht fast den ganzen Arbeitsspeicher"},
    "check.chat_large.detail": {
        "en": "It needs {need}. A smaller chat model answers faster and leaves room for other apps.",
        "de": "Es braucht {need}. Ein kleineres Chatmodell antwortet schneller und lässt Platz für andere Apps.",
    },
    "check.chat_other": {"en": "Choose another model", "de": "Anderes Modell wählen"},
    "check.no_vision": {"en": "The part of “{name}” that looks at images is missing", "de": "Von „{name}“ fehlt der Teil, der Bilder ansieht"},
    "check.no_vision.detail": {
        "en": "Images and scanned pages in the chat need it.",
        "de": "Bilder und eingescannte Seiten im Chat brauchen ihn.",
    },

    "check.disk_low": {"en": "Only {free} are free on this drive", "de": "Auf diesem Laufwerk sind nur noch {free} frei"},
    "check.disk_low.detail": {
        "en": "Below {needed} Studio starts no images any more. Chats go on.",
        "de": "Unter {needed} beginnt Studio keine Bilder mehr. Chats gehen weiter.",
    },
    "check.disk_low.steps": {
        "en": "Models take up the most: remove those you do not use on the Models page. Studio's trash also counts.",
        "de": "Am meisten belegen Modelle: Entferne auf der Seite Modelle, was du nicht benutzt. Auch Studios Papierkorb zählt mit.",
    },
    "check.memory": {"en": "Memory is very short right now", "de": "Der Arbeitsspeicher ist gerade sehr knapp"},
    "check.memory.steps": {
        "en": "Close other large apps. Studio waits with large models until there is room.",
        "de": "Schließ andere große Apps. Studio wartet mit großen Modellen, bis Platz ist.",
    },

    "check.queue_paused.one": {
        "en": "One image waits because the queue is paused",
        "de": "Ein Bild wartet, weil die Warteschlange angehalten ist",
    },
    "check.queue_paused": {
        "en": "{count} images wait because the queue is paused",
        "de": "{count} Bilder warten, weil die Warteschlange angehalten ist",
    },
    "check.queue_resume": {"en": "Continue the queue", "de": "Warteschlange fortsetzen"},
    "check.queue_stuck": {"en": "The image queue does not move on", "de": "Die Bild-Warteschlange kommt nicht weiter"},
    "check.queue_stuck.detail": {
        "en": "Images wait, but none is being worked on and nothing holds them.",
        "de": "Bilder warten, aber keins ist in Arbeit, und nichts hält sie auf.",
    },
    "check.queue_wake": {"en": "Start it again", "de": "Neu anstoßen"},
    "check.queue_held": {"en": "Images are waiting", "de": "Bilder warten"},

    "check.folder_gone.one": {
        "en": "One shared folder cannot be found",
        "de": "Ein freigegebener Ordner ist nicht zu finden",
    },
    "check.folder_gone": {
        "en": "{count} shared folders cannot be found",
        "de": "{count} freigegebene Ordner sind nicht zu finden",
    },
    "check.folder_locked.one": {
        "en": "Studio may not read one shared folder",
        "de": "Einen freigegebenen Ordner darf Studio nicht lesen",
    },
    "check.folder_locked": {
        "en": "Studio may not read {count} shared folders",
        "de": "{count} freigegebene Ordner darf Studio nicht lesen",
    },
    "check.folder_locked.steps_mac": {
        "en": "Allow it in System Settings, Privacy & Security, Files & Folders. Then check again.",
        "de": "Erlaube es in den Systemeinstellungen unter Datenschutz & Sicherheit, Dateien & Ordner. Prüfe danach noch einmal.",
    },
    "check.folder_locked.steps": {
        "en": "Give your account the right to read the folder. Then check again.",
        "de": "Gib deinem Konto das Recht, den Ordner zu lesen. Prüfe danach noch einmal.",
    },
    "check.files_unread.one": {
        "en": "One file in your folders could not be read",
        "de": "Eine Datei in deinen Ordnern ließ sich nicht lesen",
    },
    "check.files_unread": {
        "en": "{count} files in your folders could not be read",
        "de": "{count} Dateien in deinen Ordnern ließen sich nicht lesen",
    },
    "check.files_unread.detail": {
        "en": "Knowledge does not find them. The settings show which ones and why.",
        "de": "Das Wissen findet sie nicht. Die Einstellungen zeigen, welche und warum.",
    },
    "check.knowledge_model": {"en": "Knowledge has folders but no model to search them", "de": "Das Wissen hat Ordner, aber kein Modell zum Suchen"},
    "check.open_folders": {"en": "Open the folders", "de": "Ordner öffnen"},

    "check.no_dictation": {"en": "To dictate and talk, a model is still missing", "de": "Zum Diktieren und Sprechen fehlt noch ein Modell"},
    "check.no_describe": {
        "en": "To describe images, a model is still missing",
        "de": "Zum Beschreiben von Bildern fehlt noch ein Modell",
    },
    "check.optional": {"en": "Studio works without it.", "de": "Studio funktioniert auch ohne."},

    "check.backup_late": {"en": "The automatic backup is overdue", "de": "Die automatische Sicherung ist überfällig"},
    "check.backup_late.detail": {
        "en": "The last one failed. The reason stands with the backups.",
        "de": "Die letzte ist fehlgeschlagen. Der Grund steht bei den Sicherungen.",
    },
    "check.backup_none": {"en": "There is no backup of your content", "de": "Es gibt keine Sicherung deiner Inhalte"},
    "check.backup_none.detail": {
        "en": "If this computer breaks, chats, images and settings are gone. An automatic backup to another drive takes one minute to set up.",
        "de": "Geht dieser Computer kaputt, sind Chats, Bilder und Einstellungen weg. Eine automatische Sicherung auf ein anderes Laufwerk ist in einer Minute eingerichtet.",
    },
    "check.open_backup": {"en": "Open backups", "de": "Sicherungen öffnen"},
})


@dataclass
class Fix:
    id: str
    label: str
    #: Asked before it runs.
    ask: str | None = None
    #: The page the interface opens instead of a repair here: models, backup, knowledge
    open: str | None = None
    harmless: bool = False
    run: Callable[[], Any] | None = None

    def view(self) -> dict[str, Any]:
        return {"id": self.id, "label": self.label, "ask": self.ask, "open": self.open, "harmless": self.harmless}


@dataclass
class Finding:
    id: str
    level: str
    title: str
    detail: str | None = None
    steps: str | None = None
    fixes: list[Fix] = field(default_factory=list)
    check: str = ""

    def view(self) -> dict[str, Any]:
        return {"id": self.id, "check": self.check, "level": self.level, "title": self.title, "detail": self.detail,
                "steps": self.steps, "fixes": [f.view() for f in self.fixes]}


def _name(settings: Any, folder: Path) -> str:
    """A folder of Studio; of one elsewhere only the last part."""
    shown = settings.display_path(folder)
    return folder.name if Path(shown).is_absolute() else shown


def _only_names(studio: Any, text: str | None) -> str | None:
    """The engine names files with their whole path. The person copies this page for others."""
    settings = studio.settings
    for path in (getattr(studio.engine, "binary", None), settings.models_dir, settings.home):
        if text and path and Path(path).name:
            text = text.replace(str(path), Path(path).name)
    return text


def _count(key: str, count: int) -> str:
    return msg(key + ".one" if count == 1 else key, count=count)


def _open(page: str, label: str) -> Fix:
    return Fix(f"open:{page}", msg(label), open=page)


# ---- the parts, each one alone ------------------------------------------------------------------


def _program(studio: Any, slow: dict[str, Any]) -> list[Finding]:
    out = []
    restarts = sum(int(info.get("restarts") or 0) for info in list(studio.health.values()))
    if restarts:
        out.append(Finding("restarts", HINT, _count("check.restarts", restarts), msg("check.restarts.detail"),
                           msg("check.restarts.steps")))
    if studio.update_locked():
        out.append(Finding("update", HINT, msg("check.update_waits"), steps=msg("check.update_waits.steps")))
    if studio.betrieb.memory.get("pressure") == "kritisch":
        out.append(Finding("memory", HINT, msg("check.memory"), steps=msg("check.memory.steps")))
    return out


def _folders(studio: Any, slow: dict[str, Any]) -> list[Finding]:
    out = [Finding(f"folder:{name}", PROBLEM, msg("check.not_writable", folder=name), msg("check.not_writable.detail"),
                   msg("check.not_writable.steps")) for name in slow["locked"]]
    if studio.settings.models_missing:
        out.append(Finding("drive", PROBLEM, msg("check.drive"), steps=msg("check.drive.steps")))
    return out


def _private(studio: Any, slow: dict[str, Any]) -> list[Finding]:
    out = []
    files = slow["readable"]
    if files:
        out.append(Finding("private", PROBLEM, _count("check.readable", len(files)), msg("check.readable.detail"),
                           fixes=[Fix("private", msg("check.readable.fix"), harmless=True, run=lambda: make_private(files))]))
    if slow["open"]:
        folder = studio.settings.display_path(studio.settings.data_dir)
        out.append(Finding("open_folder", HINT, msg("check.open_folder"), msg("check.open_folder.detail", folder=folder),
                           msg("check.open_folder.steps")))
    return out


def _damaged(studio: Any, slow: dict[str, Any]) -> list[Finding]:
    out = []
    settings = studio.settings
    folder = settings.display_path(settings.broken_dir)
    chats = studio.chats.broken_view()
    if chats:
        out.append(Finding("chats", PROBLEM, _count("check.broken_chats", len(chats)),
                           msg("check.broken_chats.detail", folder=folder), msg("check.broken.steps"),
                           [_open("backup", "check.open_backups")]))
    files = set_aside_view(settings.broken_dir, folder)
    if files:
        names = ", ".join(sorted({f["file"] for f in files}))
        out.append(Finding("files", PROBLEM, _count("check.broken_files", len(files)),
                           msg("check.broken_files.detail", names=names, folder=folder), msg("check.broken.steps"),
                           [_open("backup", "check.open_backups")]))
    return out


def _models(studio: Any, slow: dict[str, Any]) -> list[Finding]:
    manager = getattr(studio, "models", None)
    if manager is None or studio.settings.models_missing:
        return []
    out = []
    wrong = set(studio.manifest.problems)
    for row in slow["models"].get("models", []):
        entry = manager.cat.get(row["id"])
        if entry is None or row["state"] in ("queued", "downloading", "verifying", "installing"):
            continue
        name = " · ".join(filter(None, (row["name"], row["variant"])))
        keys = {manager.key(manager.dirs.target(entry, f)) for f in entry.files if not f.unpack}
        size = fmt_bytes(row["remaining_bytes"] or row["size_bytes"])
        if wrong & keys:
            wrong -= keys
            load = _may_load(entry)
            out.append(Finding(f"changed:{entry.id}", PROBLEM, msg("check.model_changed", name=name),
                               msg("check.model_changed.detail"),
                               None if load else msg("check.model_changed.steps" if entry.retired else "check.model_offline"),
                               [_download(manager, entry, msg("check.model_again", size=fmt_bytes(row["size_bytes"])))] if load else
                               [_open("models", "check.open_models")]))
        elif _half(manager, entry, row):
            present = sum(int(f.get("present_bytes") or 0) for f in row["files"])
            done = fmt_bytes(present)
            fixes = [_download(manager, entry, msg("check.model_resume", size=size))] if _may_load(entry) else []
            fixes.append(Fix(f"clean:{entry.id}", msg("check.model_clean"), ask=msg("check.model_clean.ask", done=done, name=name),
                             run=lambda eid=entry.id: manager.cancel(eid)))
            out.append(Finding(f"half:{entry.id}", HINT, msg("check.model_half", name=name),
                               msg("check.model_half.detail", done=done, total=fmt_bytes(row["size_bytes"])), fixes=fixes))
        elif row["state"] == "installed" and not row["verified"] and row["checkable"]:
            out.append(Finding(f"unchecked:{entry.id}", HINT, msg("check.model_unchecked", name=name),
                               msg("check.model_unchecked.detail"),
                               fixes=[Fix(f"verify:{entry.id}", msg("check.model_verify"), harmless=True,
                                          run=lambda eid=entry.id: manager.verify(eid))]))
    lost = slow["models"].get("unlisted") or []
    if lost:
        out.append(Finding("unlisted", HINT, _count("check.unlisted", len(lost)),
                           msg("check.unlisted.detail", size=fmt_bytes(sum(int(u["size_bytes"]) for u in lost))),
                           fixes=[_open("models", "check.open_models")]))
    return out


def _half(manager: Any, entry: Any, row: dict[str, Any]) -> bool:
    """A download that began and stopped. Files shared with another variant alone are none."""
    if row["state"] in ("paused", "failed"):
        return (row["job"] or {}).get("kind") != "verify"
    if row["install"] == "complete":
        return False
    targets = (manager.dirs.target(entry, f) for f in entry.files)
    return any(t.with_name(t.name + ".part").is_file() for t in targets)


def _may_load(entry: Any) -> bool:
    return not entry.retired and (not enterprise.enabled() or entry.id in enterprise.downloads())


def _download(manager: Any, entry: Any, label: str) -> Fix:
    return Fix(f"download:{entry.id}", label, run=lambda: manager.download(entry.id))


ENGINE_NAMES = {"llamacpp": "llama.cpp", "sdcpp": "stable-diffusion.cpp"}


def _engines(studio: Any, slow: dict[str, Any]) -> list[Finding]:
    out = []
    manager = getattr(studio, "models", None)
    for kind, name in ENGINE_NAMES.items():
        used = slow["builds"].get(kind)
        wanted = catalog_mod.engine_for(manager.cat, f"engine:{kind}", manager.hw) if manager and used else None
        build = (wanted.engine or {}).get("build") if wanted else None
        if not build or build == used or manager.install(wanted)[0] == "complete":
            continue
        out.append(Finding(f"engine:{kind}", HINT, msg("check.engine_old", name=name),
                           msg("check.engine_old.detail", used=used, wanted=build),
                           None if _may_load(wanted) else msg("check.model_offline"),
                           [_download(manager, wanted, msg("check.engine_new", wanted=build,
                                                           size=fmt_bytes(remaining_bytes(wanted, manager.dirs))))]
                           if _may_load(wanted) else []))
    features = slow["features"]
    images = features.get("images") or {}
    if images.get("supported") and not images.get("available") and images.get("reason") in ("engine_missing", "not_ready"):
        out.append(Finding("image_engine", HINT, msg("check.image_engine"), _only_names(studio, images.get("detail")),
                           fixes=[_open("models", "check.open_models")]))
    return out


def _chat(studio: Any, slow: dict[str, Any]) -> list[Finding]:
    chat = slow["features"].get("chat") or {}
    models = [_open("models", "check.open_models")]
    if chat.get("reason") == "model_missing" and not studio.settings.models_missing:
        return [Finding("chat", PROBLEM, msg("check.no_chat"), msg("check.no_chat.detail"), fixes=models)]
    if chat.get("reason") == "engine_missing":
        return [Finding("chat_engine", PROBLEM, msg("check.engine_missing"), chat.get("detail"), fixes=models)]
    manager = getattr(studio, "models", None)
    entry = manager.cat.get(manager.active_chat) if manager is not None and manager.active_chat else None
    if entry is None or chat.get("reason"):
        return []
    out = []
    fit = catalog_mod.entry_fit(entry, manager.hw) or {}
    if fit.get("fit") in ("too_large", "tight"):
        large = fit["fit"] == "too_large"
        out.append(Finding("chat_size", PROBLEM if large else HINT,
                           msg("check.chat_large" if large else "check.chat_tight", name=entry.name),
                           msg("check.chat_large.detail", need=fmt_bytes(fit.get("needed_bytes"))),
                           fixes=[_open("models", "check.chat_other")]))
    if entry.vision and not studio.llm.vision:
        incomplete = manager.install(entry)[0] != "complete"
        out.append(Finding("vision", HINT, msg("check.no_vision", name=entry.name), msg("check.no_vision.detail"),
                           fixes=[_download(manager, entry, msg("check.model_resume", size=fmt_bytes(remaining_bytes(entry, manager.dirs))))]
                           if incomplete and _may_load(entry) else models))
    return out


def _disk(studio: Any, slow: dict[str, Any]) -> list[Finding]:
    disk = studio.betrieb.view()["disk"]
    free, needed = disk.get("free"), disk.get("min_free")
    if free is None or not needed or free >= needed * DISK_SOON:
        return []
    return [Finding("disk", PROBLEM if free < needed else HINT, msg("check.disk_low", free=fmt_bytes(free)),
                    msg("check.disk_low.detail", needed=fmt_bytes(needed)), msg("check.disk_low.steps"),
                    [_open("models", "check.open_models")])]


def _queue(studio: Any, slow: dict[str, Any]) -> list[Finding]:
    jobs = studio.jobs
    waiting = len(jobs.waiting())
    if not waiting:
        return []
    if jobs.user_paused:
        return [Finding("queue_paused", HINT, _count("check.queue_paused", waiting),
                        fixes=[Fix("queue", msg("check.queue_resume"), run=lambda: jobs.set_paused(False))])]
    held = studio.betrieb.queue_gate()
    if held:
        return [Finding("queue_held", HINT, msg("check.queue_held"), held[1])]
    if jobs.running() is None and jobs.may_start() and jobs.worker_state in ("idle", "stopped") and not studio.update_locked():
        return [Finding("queue_stuck", PROBLEM, msg("check.queue_stuck"), msg("check.queue_stuck.detail"),
                        fixes=[Fix("wake", msg("check.queue_wake"), harmless=True, run=jobs.wake)])]
    return []


def _knowledge(studio: Any, slow: dict[str, Any]) -> list[Finding]:
    rows = slow["shared"]
    if not rows:
        return []
    out = []
    folders = [_open("knowledge", "check.open_folders")]
    gone = sum(1 for r in rows if r["fehlt"])
    if gone:
        out.append(Finding("folder_gone", HINT, _count("check.folder_gone", gone), fixes=folders))
    locked = sum(1 for r in rows if r["gesperrt"] and not r["fehlt"])
    if locked:
        mac = platform_support.os_name() == "macos"
        out.append(Finding("folder_locked", PROBLEM, _count("check.folder_locked", locked),
                           steps=msg("check.folder_locked.steps_mac" if mac else "check.folder_locked.steps"), fixes=folders))
    unread = sum(int(r["fehler"]) for r in rows)
    if unread:
        out.append(Finding("files_unread", HINT, _count("check.files_unread", unread), msg("check.files_unread.detail"), fixes=folders))
    knowledge = slow["features"].get("knowledge") or {}
    if knowledge.get("reason") in ("model_missing", "engine_missing"):
        out.append(Finding("knowledge_model", PROBLEM, msg("check.knowledge_model"), knowledge.get("detail"),
                           fixes=[_open("models", "check.open_models")]))
    return out


def _speech(studio: Any, slow: dict[str, Any]) -> list[Finding]:
    out = []
    models = [_open("models", "check.open_models")]
    if (slow["features"].get("dictation") or {}).get("reason") in ("model_missing", "engine_missing"):
        out.append(Finding("dictation", HINT, msg("check.no_dictation"), msg("check.optional"), fixes=models))
    if studio.einstellungen.get("bilder_beschreiben") and (slow["features"].get("describe") or {}).get("reason") == "model_missing" \
            and studio.images.count():
        out.append(Finding("describe", HINT, msg("check.no_describe"), msg("check.optional"), fixes=models))
    return out


def _backup(studio: Any, slow: dict[str, Any]) -> list[Finding]:
    if enterprise.managed():
        return []  # the volume belongs to the IT, and so does its backup
    auto = studio.backups.auto
    open_backup = [_open("backup", "check.open_backup")]
    if auto.overdue():
        # The reason names the folder of the backup, and the person copies this page for others
        return [Finding("backup_late", PROBLEM, msg("check.backup_late"),
                        msg("check.backup_late.detail") if auto.error else None, fixes=open_backup)]
    if auto.every == "off" and not auto.last and len(studio.chats.list()) >= 5:
        return [Finding("backup_none", HINT, msg("check.backup_none"), msg("check.backup_none.detail"), fixes=open_backup)]
    return []


CHECKS: tuple[tuple[str, Callable[[Any, dict[str, Any]], list[Finding]]], ...] = (
    ("program", _program), ("folders", _folders), ("private", _private), ("damaged", _damaged), ("models", _models),
    ("engines", _engines), ("chat", _chat), ("disk", _disk), ("queue", _queue), ("knowledge", _knowledge),
    ("speech", _speech), ("backup", _backup),
)


# ---- looking and repairing ----------------------------------------------------------------------


def _writable(folder: Path) -> bool:
    if not folder.is_dir():
        return not folder.exists()  # made when it is needed
    try:
        with tempfile.TemporaryFile(prefix=".check-", dir=folder):
            return True
    except OSError:
        return False


def readable_by_others(folder: Path) -> list[Path]:
    """Files with content of the person that other accounts can read. Windows has no such modes: `open_to_all_accounts`."""
    if platform_support.IS_WINDOWS:
        return []
    found: list[Path] = []
    seen = 0
    for where, dirs, names in os.walk(folder):
        dirs[:] = [d for d in dirs if not Path(where, d).is_symlink()]
        for name in names:
            seen += 1
            if seen > MAX_FILES:
                return found
            if not name.endswith(".json"):
                continue
            path = Path(where, name)
            try:
                mode = path.lstat().st_mode
            except OSError:
                continue
            if stat.S_ISREG(mode) and mode & 0o077:
                found.append(path)
    return found


def make_private(files: list[Path]) -> None:
    for path in files:
        try:
            os.chmod(path, 0o600, follow_symlinks=os.chmod not in os.supports_follow_symlinks)
        except FileNotFoundError:
            continue  # deleted meanwhile


def _slow(studio: Any) -> dict[str, Any]:
    """What reads the disk. Runs in a thread."""
    settings = studio.settings
    manager = getattr(studio, "models", None)
    folders = [settings.data_dir, settings.media_dir]
    if not enterprise.managed() and not settings.models_missing:
        folders.append(settings.models_dir)
    if not settings.models_missing:
        studio.manifest.quick_check()
    roots = {kind: settings.engine_root / name for kind, name in ENGINE_NAMES.items()}
    return {
        "locked": [_name(settings, f) for f in folders if not _writable(f)],
        "readable": readable_by_others(settings.data_dir),
        "open": not enterprise.managed() and platform_support.open_to_all_accounts(settings.data_dir),
        "models": manager.list_view() if manager is not None else {},
        "builds": {kind: current_build(root, ENGINE_BINARIES[kind]) for kind, root in roots.items()},
        "shared": studio.wissen.folders_view(),
        "features": studio.features_view(),
    }


async def look(studio: Any) -> tuple[list[dict[str, Any]], list[Finding]]:
    """All parts with their state, and everything that was found."""
    slow = await asyncio.to_thread(_slow, studio)
    parts, findings = [], []
    for name, check in CHECKS:
        try:
            found = check(studio, slow)
        except Exception:  # noqa: BLE001 - one part must not take the others with it
            log.exception("Self-check: part %s failed", name)
            found = [Finding(f"failed:{name}", HINT, msg("check.failed"), msg("check.failed.detail"))]
        for finding in found:
            finding.check = name
        findings += found
        parts.append({"id": name, "name": msg(f"check.name.{name}"),
                      "state": PROBLEM if any(f.level == PROBLEM for f in found) else HINT if found else "ok"})
    findings.sort(key=lambda f: f.level != PROBLEM)
    return parts, findings


class FixIn(BaseModel):
    id: str = Field(min_length=1, max_length=200)


def register(app: Any, studio: Any) -> None:
    async def view() -> dict[str, Any]:
        parts, findings = await look(studio)
        return {"at": now_iso(), "checks": parts, "findings": [f.view() for f in findings],
                "models_check": studio.manifest.view()}

    @app.get(PREFIX)
    async def self_check():
        return await view()

    @app.post(PREFIX + "/fix")
    async def self_check_fix(body: FixIn):
        _, findings = await look(studio)
        fix = next((x for f in findings for x in f.fixes if x.id == body.id and x.run is not None), None)
        if fix is None:
            raise HTTPException(409, msg("check.gone"))
        try:
            fix.run()
        except ModelError as exc:
            raise HTTPException(exc.status, exc.detail) from exc
        except OSError as exc:
            log.exception("Self-check: repair %s failed", body.id)
            raise HTTPException(500, msg("check.failed_fix", reason=exc.strerror or type(exc).__name__)) from exc
        return await view()
