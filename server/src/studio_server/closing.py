"""What Studio still works on, and what becomes of it when Studio is closed now.

`/api/status` carries the sentences as `closing`. The apps ask with exactly these words before they
quit, change the mode or lock, so that nobody fears for pictures that only wait, or loses a clip unasked."""

from __future__ import annotations

from typing import Any

from . import videos
from .i18n import msg, register

register({
    "closing.image": {"en": "An image is being made. At the next start it begins again from the beginning.",
                      "de": "Ein Bild entsteht gerade. Beim nächsten Start beginnt es von vorn."},
    "closing.image_one": {"en": "An image is being made and 1 more is waiting. Studio goes on with them at the next start; the image it has begun starts from the beginning.",
                          "de": "Ein Bild entsteht gerade, 1 weiteres wartet. Beim nächsten Start macht Studio damit weiter; das angefangene Bild beginnt von vorn."},
    "closing.image_more": {"en": "An image is being made and {n} more are waiting. Studio goes on with them at the next start; the image it has begun starts from the beginning.",
                           "de": "Ein Bild entsteht gerade, {n} weitere warten. Beim nächsten Start macht Studio damit weiter; das angefangene Bild beginnt von vorn."},
    "closing.waiting_one": {"en": "1 image is still waiting. It is kept for the next start.",
                            "de": "1 Bild wartet noch. Es bleibt für den nächsten Start aufgehoben."},
    "closing.waiting_more": {"en": "{n} images are still waiting. They are kept for the next start.",
                             "de": "{n} Bilder warten noch. Sie bleiben für den nächsten Start aufgehoben."},
    "closing.video": {"en": "The video “{title}” is not finished yet. At the next start it begins again from the beginning.",
                      "de": "Das Video „{title}“ ist noch nicht fertig. Beim nächsten Start beginnt es von vorn."},
    "closing.video_parts": {"en": "The video “{title}” is not finished yet. {done} of {total} parts are kept, and it goes on from there at the next start.",
                            "de": "Das Video „{title}“ ist noch nicht fertig. {done} von {total} Teilen bleiben erhalten, und beim nächsten Start geht es dort weiter."},
    "closing.tool": {"en": "A tool of the workspace is still working. It stops here, and you would have to start it again.",
                     "de": "Ein Werkzeug im Arbeitsbereich arbeitet noch. Es bricht hier ab, und du müsstest es neu starten."},
    "closing.tools": {"en": "{n} tools of the workspace are still working. They stop here, and you would have to start them again.",
                      "de": "{n} Werkzeuge im Arbeitsbereich arbeiten noch. Sie brechen hier ab, und du müsstest sie neu starten."},
    "closing.answer": {"en": "An answer is still being written. It stops here.",
                       "de": "Eine Antwort wird gerade geschrieben. Sie bricht hier ab."},
    "closing.unsaved": {"en": "An answer could not be saved yet because the disk is full. It is lost unless you free up some space first.",
                        "de": "Eine Antwort ist noch nicht gespeichert, weil kein Speicherplatz mehr frei ist. Sie geht verloren, wenn du nicht erst Platz frei machst."},
    "closing.agent": {"en": "The agent for a folder is still working. It stops here.",
                      "de": "Der Agent für einen Ordner arbeitet noch. Er hört hier auf."},
    "closing.download": {"en": "“{name}” is still being downloaded. The download pauses, and you can continue it later under “Models”.",
                         "de": "„{name}“ wird noch geladen. Der Download hält an, und du kannst ihn später unter „Modelle“ fortsetzen."},
    "closing.downloads": {"en": "{n} models are still being downloaded. The downloads pause, and you can continue them later under “Models”.",
                          "de": "{n} Modelle werden noch geladen. Die Downloads halten an, und du kannst sie später unter „Modelle“ fortsetzen."},
    "closing.import": {"en": "A file for “{name}” is still being copied. That stops here, and you would have to choose the file again.",
                       "de": "Eine Datei für „{name}“ wird noch kopiert. Das bricht hier ab, und du müsstest die Datei noch einmal auswählen."},
    "closing.backup": {"en": "Studio is still working on a backup. That stops here, and you would have to start it again.",
                       "de": "Studio arbeitet noch an einer Sicherung. Das bricht hier ab, und du müsstest es neu starten."},
    "closing.update_fetch": {"en": "An update is being downloaded. That stops here, and you can start it again later in Settings.",
                             "de": "Ein Update wird gerade geladen. Das bricht hier ab, und du kannst es später in den Einstellungen neu starten."},
    "closing.update": {"en": "An update is being installed. The next start finishes it.",
                       "de": "Ein Update wird gerade installiert. Der nächste Start bringt es zu Ende."},
})


def sentences(studio: Any) -> list[str]:
    """One entry for each kind of work, in the language of the interface. Empty: nothing is lost by closing."""
    found: list[str] = []
    running, waiting = studio.jobs.running() is not None, len(studio.jobs.waiting())
    if running:
        found.append(msg("closing.image") if not waiting else msg("closing.image_one") if waiting == 1 else msg("closing.image_more", n=waiting))
    elif waiting:
        found.append(msg("closing.waiting_one") if waiting == 1 else msg("closing.waiting_more", n=waiting))
    for title, done, total in studio.videos.unfinished():
        found.append(msg("closing.video_parts", title=title, done=done, total=total) if done else msg("closing.video", title=title))
    if tools := sum(not isinstance(report, videos.Report) for report in studio.media_reports):
        found.append(msg("closing.tool") if tools == 1 else msg("closing.tools", n=tools))
    agent = studio.folder_agent.busy()
    if agent:
        found.append(msg("closing.agent"))
    # A model that only loads has begun nothing: Studio may do that while the person types
    if studio.assistant.chat_runs or studio.assistant.preparing or studio.llm.state == "generating" and not agent:
        found.append(msg("closing.answer"))
    if studio.chats.unsaved or studio.chats.unsaved_trash:
        found.append(msg("closing.unsaved"))
    active = [job for job in studio.models.jobs.values() if job.state in ("queued", "running")]
    downloads = [job.entry.name for job in active if job.kind == "download"]
    if downloads:
        found.append(msg("closing.download", name=downloads[0]) if len(downloads) == 1 else msg("closing.downloads", n=len(downloads)))
    found += [msg("closing.import", name=job.entry.name) for job in active if job.importing]
    if studio.backups.running:
        found.append(msg("closing.backup"))
    if studio.updates.running:
        found.append(msg("closing.update") if studio.updates.goes_on else msg("closing.update_fetch"))
    return found
