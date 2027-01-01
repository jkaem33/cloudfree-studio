"""Message catalog of app.py (keys `app.*`). Registered on import."""

from __future__ import annotations

from . import i18n

i18n.register({
    # Default questions when only documents or images are sent (visible as the question)
    "app.default_question.doc": {
        "en": "What is this about? Briefly summarize the most important points.",
        "de": "Worum geht es? Fasse das Wichtigste kurz zusammen.",
    },
    "app.default_question.docs": {
        "en": "What are these documents about? Briefly summarize the most important points.",
        "de": "Worum geht es in diesen Dokumenten? Fasse das Wichtigste kurz zusammen.",
    },
    "app.default_question.image": {
        "en": "What can be seen in the image? Describe it briefly.",
        "de": "Was ist auf dem Bild zu sehen? Beschreib es kurz.",
    },
    "app.default_question.images": {
        "en": "What can be seen in these images? Describe them briefly.",
        "de": "Was ist auf diesen Bildern zu sehen? Beschreib sie kurz.",
    },
    # Reasons why something waits (shown in status and messages)
    "app.idle.recognizing": {"en": "A tool is working with a picture", "de": "Ein Werkzeug arbeitet mit einem Bild"},
    "app.idle.qwen_answering": {"en": "An answer is being written", "de": "Eine Antwort entsteht"},
    "app.gate.engine_check_load": {
        "en": "The image engine is being checked right now. The chat model loads only afterwards; try again in a moment.",
        "de": "Die Bild-Engine wird gerade geprüft. Das Chatmodell lädt erst danach; versuch es gleich noch einmal.",
    },
    "app.gate.engine_check": {"en": "Engine check running", "de": "Engine-Prüfung läuft"},
    "app.gate.image_job_waiting": {"en": "Image job waiting", "de": "Bildauftrag wartet"},
    "app.gate.qwen_loading": {"en": "The chat model is loading", "de": "Das Chatmodell lädt"},
    "app.gate.qwen_busy": {"en": "The chat model is working", "de": "Das Chatmodell arbeitet"},
    "app.gate.memory_unmeasurable": {"en": "Memory cannot be measured", "de": "Arbeitsspeicher nicht messbar"},
    "app.gate.pressure_critical": {"en": "Memory pressure critical", "de": "Speicherdruck kritisch"},
    "app.gate.pressure_high": {"en": "Memory pressure high", "de": "Speicherdruck erhöht"},
    "app.gate.low_memory": {"en": "Not enough memory free", "de": "Zu wenig Arbeitsspeicher frei"},
    "app.gate.no_helper": {"en": "No helper model", "de": "Kein Helfer-Modell"},
    "app.gate.qwen_ready": {"en": "The chat model is ready", "de": "Das Chatmodell ist bereit"},
    # Knowledge (shared folders) next to a chat question
    "app.knowledge.no_folders": {
        "en": "You have not shared any folders for knowledge yet.",
        "de": "Du hast noch keine Ordner für das Wissen freigegeben.",
    },
    "app.knowledge.no_model": {
        "en": "The model for the knowledge search is missing, so the answer has no sources.",
        "de": "Das Modell für die Wissenssuche fehlt, deshalb ohne Fundstellen.",
    },
    "app.knowledge.not_indexed": {
        "en": "Cloudfree Studio has not read your folders yet. It does that when the computer is not doing anything else. "
              "“Read now” under Settings › Knowledge starts it at once.",
        "de": "Cloudfree Studio hat deine Ordner noch nicht gelesen. Es macht das, wenn der Computer nichts anderes tut. "
              "Mit „Jetzt einlesen“ unter Einstellungen › Wissen geht es sofort.",
    },
    "app.knowledge.being_read": {
        "en": "Cloudfree Studio is reading your folders right now and has nothing ready yet. Ask again in a moment.",
        "de": "Cloudfree Studio liest deine Ordner gerade ein und hat noch nichts fertig. Frag gleich noch einmal.",
    },
    "app.knowledge.nothing_readable": {
        "en": "There is nothing in your folders that Cloudfree Studio can read. Settings › Knowledge says why.",
        "de": "In deinen Ordnern liegt nichts, was Cloudfree Studio lesen kann. Unter Einstellungen › Wissen steht, warum.",
    },
    "app.knowledge.nothing_found": {
        "en": "Nothing relevant was found in your folders.",
        "de": "In deinen Ordnern stand nichts Passendes.",
    },
    "app.knowledge.nothing_yet": {
        "en": "Nothing relevant was found in what Cloudfree Studio has read so far. {n} files are not read yet.",
        "de": "In dem, was Cloudfree Studio schon gelesen hat, stand nichts Passendes. {n} Dateien sind noch nicht gelesen.",
    },
    "app.knowledge.nothing_yet_one": {
        "en": "Nothing relevant was found in what Cloudfree Studio has read so far. One file is not read yet.",
        "de": "In dem, was Cloudfree Studio schon gelesen hat, stand nichts Passendes. Eine Datei ist noch nicht gelesen.",
    },
    "app.knowledge.nothing_yet_folders": {
        "en": "Nothing relevant was found in what Cloudfree Studio has read so far. {n} folders are not read yet.",
        "de": "In dem, was Cloudfree Studio schon gelesen hat, stand nichts Passendes. {n} Ordner sind noch nicht gelesen.",
    },
    "app.knowledge.nothing_yet_folder": {
        "en": "Nothing relevant was found in what Cloudfree Studio has read so far. One folder is not read yet.",
        "de": "In dem, was Cloudfree Studio schon gelesen hat, stand nichts Passendes. Ein Ordner ist noch nicht gelesen.",
    },
    # shown below the passages that were found, also long after the files have been read
    "app.knowledge.not_all": {
        "en": "{n} files were not read yet during this search. Ask again later, then Cloudfree Studio looks there too.",
        "de": "{n} Dateien waren beim Suchen noch nicht gelesen. Frag später noch einmal, dann sucht Cloudfree Studio auch dort.",
    },
    "app.knowledge.not_all_one": {
        "en": "One file was not read yet during this search. Ask again later, then Cloudfree Studio looks there too.",
        "de": "Eine Datei war beim Suchen noch nicht gelesen. Frag später noch einmal, dann sucht Cloudfree Studio auch dort.",
    },
    "app.knowledge.not_all_folders": {
        "en": "{n} folders were not read yet during this search. Ask again later, then Cloudfree Studio looks there too.",
        "de": "{n} Ordner waren beim Suchen noch nicht gelesen. Frag später noch einmal, dann sucht Cloudfree Studio auch dort.",
    },
    "app.knowledge.not_all_folder": {
        "en": "One folder was not read yet during this search. Ask again later, then Cloudfree Studio looks there too.",
        "de": "Ein Ordner war beim Suchen noch nicht gelesen. Frag später noch einmal, dann sucht Cloudfree Studio auch dort.",
    },
    "app.task.ended": {"en": "Task ended", "de": "Aufgabe hat sich beendet"},
    # HTTP errors
    "app.not_found": {"en": "Not found.", "de": "Nicht gefunden."},
    "app.method_not_allowed": {"en": "Method not allowed.", "de": "Methode nicht erlaubt."},
    "app.models_check_running": {"en": "The check is already running.", "de": "Die Prüfung läuft schon."},
    "app.models_check_busy": {
        "en": "The check is running right now. Please wait until it is finished.",
        "de": "Die Prüfung läuft gerade. Bitte warte, bis sie fertig ist.",
    },
    "app.export_pick": {"en": "Choose at least one of chats, images and videos.", "de": "Wähl mindestens eines aus: Chats, Bilder oder Videos."},
    "app.persona_missing": {
        "en": "This persona does not exist (anymore).",
        "de": "Diese Rolle gibt es nicht (mehr).",
    },
    "app.chat_not_found": {"en": "Chat not found.", "de": "Chat nicht gefunden."},
    "app.chat_not_empty": {"en": "There is already something in this chat, so it stays.", "de": "In diesem Chat steht schon etwas, deshalb bleibt er."},
    "app.nothing_to_change": {"en": "Nothing to change.", "de": "Nichts zu ändern."},
    "app.title_empty": {"en": "The title must not be empty.", "de": "Titel darf nicht leer sein."},
    "app.pinned_bool": {"en": "Pinning needs true or false.", "de": "Anheften braucht true oder false."},
    "app.no_vision_send": {
        "en": "The chat model cannot look at images here. Send the question without an image.",
        "de": "Das Chatmodell kann hier keine Bilder ansehen. Schick die Frage ohne Bild.",
    },
    "app.message_empty": {"en": "The message is empty.", "de": "Die Nachricht ist leer."},
    "app.document_missing": {
        "en": "This document does not exist (anymore).",
        "de": "Dieses Dokument gibt es nicht (mehr).",
    },
    "app.no_vision": {
        "en": "The chat model cannot look at images here: its image part is missing.",
        "de": "Das Chatmodell kann hier keine Bilder ansehen: Sein Bild-Teil fehlt.",
    },
    "app.image_not_found": {"en": "Image not found.", "de": "Bild nicht gefunden."},
    "app.chat_image_missing": {"en": "This image does not exist (anymore).", "de": "Dieses Bild gibt es nicht (mehr)."},
    "app.dictation_no_model": {
        "en": "Dictation needs a Whisper model. Install one on the Models page.",
        "de": "Zum Diktieren fehlt noch ein Whisper-Modell. Installier eines auf der Seite „Modelle“.",
    },
    "app.dictation_language": {
        "en": "Unknown language. Allowed: de, en, auto.",
        "de": "Unbekannte Sprache. Erlaubt: de, en, auto.",
    },
    "app.dictation_blocked": {
        "en": "Dictation is not possible right now: {reason}. Try again in a moment.",
        "de": "Diktieren geht gerade nicht: {reason}. Versuch es gleich noch einmal.",
    },
    "app.dictation_failed": {
        "en": "Dictation did not work. Try again.",
        "de": "Diktieren hat nicht geklappt. Versuch es noch einmal.",
    },
    "app.chat_document_missing": {
        "en": "This document does not exist in this chat.",
        "de": "Dieses Dokument gibt es in diesem Chat nicht.",
    },
    "app.version_cards": {
        "en": "The current answer shows images. They would disappear from the chat, so it stays in place. "
              "You can still read the earlier answer here.",
        "de": "Die aktuelle Antwort zeigt Bilder. Sie würden aus dem Chat verschwinden, deshalb bleibt sie "
              "stehen. Die frühere Antwort kannst du hier weiterhin lesen.",
    },
    "app.message_missing": {
        "en": "This message does not exist (anymore).",
        "de": "Diese Nachricht gibt es nicht (mehr).",
    },
    "app.answer_missing": {"en": "This answer does not exist (anymore).", "de": "Diese Antwort gibt es nicht (mehr)."},
    "app.chat_not_temporary": {
        "en": "This chat is saved already, or it does not exist (anymore).",
        "de": "Dieser Chat ist schon gespeichert, oder es gibt ihn nicht (mehr).",
    },
    "app.chat_trash_missing": {
        "en": "This chat is no longer among the deleted ones.",
        "de": "Dieser Chat ist nicht mehr bei den gelöschten.",
    },
    "app.chats.nothing_found": {
        "en": "Nothing about this was found in your earlier chats.",
        "de": "In deinen früheren Chats stand dazu nichts.",
    },
    "app.no_running_answer": {
        "en": "No answer is being written in this chat right now.",
        "de": "In diesem Chat entsteht gerade keine Antwort.",
    },
    "app.idea_empty": {"en": "The idea is empty.", "de": "Die Idee ist leer."},
    "app.note_missing": {"en": "This note does not exist (anymore).", "de": "Diese Notiz gibt es nicht (mehr)."},
    "app.prompt_empty": {"en": "The description is empty.", "de": "Die Beschreibung ist leer."},
    "app.bad_size": {
        "en": "Invalid image size. Allowed: {allowed}.",
        "de": "Ungültige Bildgröße. Erlaubt: {allowed}.",
    },
    "app.job_not_found": {"en": "Job not found.", "de": "Auftrag nicht gefunden."},
    "app.not_a_sheet": {
        "en": "That is not an image number. Write, for example, B-0012.",
        "de": "Das ist keine Bildnummer. Schreib zum Beispiel B-0012.",
    },
    "app.sheet_in_trash": {"en": "{label} is in the trash.", "de": "{label} liegt im Papierkorb."},
    "app.sheet_missing": {"en": "{label} does not exist.", "de": "{label} gibt es nicht."},
    "app.bulk_none": {"en": "None of these images exist (anymore).", "de": "Keines der Bilder gibt es (noch)."},
    "app.image_unreadable": {
        "en": "The image file could not be read. Try again; the original stays unchanged.",
        "de": "Die Bilddatei ließ sich nicht lesen. Versuch es noch einmal; das Original bleibt unverändert.",
    },
    "app.no_metadata_suffix": {"en": "_no-metadata", "de": "_ohne-metadaten"},
    "app.upscale_prompt": {"en": "Enlarge", "de": "Vergrößern"},
    "app.edit_instruction_empty": {
        "en": "Write briefly what should change.",
        "de": "Schreib kurz, was sich ändern soll.",
    },
    "app.trash_missing": {
        "en": "This image is not in the trash (anymore).",
        "de": "Dieses Bild liegt nicht (mehr) im Papierkorb.",
    },
    "app.trash_folder": {"en": "Images from Cloudfree Studio", "de": "Bilder aus Cloudfree Studio"},
    "app.trash_in_use": {
        "en": "The images could not be moved to the Trash of this computer. If one is still open somewhere, close it and try again.",
        "de": "Die Bilder ließen sich nicht in den Papierkorb dieses Computers legen. Falls eins noch irgendwo offen ist, schließ es und versuch es noch einmal.",
    },
    "app.file_not_found": {"en": "File not found.", "de": "Datei nicht gefunden."},
    "app.vorlage_missing": {
        "en": "This reference image does not exist (anymore).",
        "de": "Diese Vorlage gibt es nicht (mehr).",
    },
    "app.vorlage_in_use": {
        "en": "A job or a character still needs this reference image.",
        "de": "Ein Auftrag oder eine Figur braucht diese Vorlage noch.",
    },
    "app.figur_missing": {
        "en": "This character does not exist (anymore).",
        "de": "Diese Figur gibt es nicht (mehr).",
    },
    "app.ui_not_built.title": {"en": "Cloudfree Studio", "de": "Cloudfree Studio"},
    "app.ui_not_built.body": {
        "en": "The interface of Studio is still missing. Start Studio again with <code>{command}</code>.",
        "de": "Die Oberfläche von Studio fehlt noch. Starte Studio neu mit <code>{command}</code>.",
    },
    "app.ui_not_built.api": {
        "en": "The server itself runs: <code>/api/status</code>.",
        "de": "Der Server selbst läuft: <code>/api/status</code>.",
    },
    # Validation errors (FastAPI/pydantic, translated)
    "app.validation.invalid": {"en": "Invalid request.", "de": "Ungültige Anfrage."},
    "app.validation.missing_field": {"en": "Field “{field}” is missing.", "de": "Feld „{field}“ fehlt."},
    "app.validation.incomplete": {"en": "Request incomplete.", "de": "Anfrage unvollständig."},
    "app.validation.not_empty": {"en": "“{field}” must not be empty.", "de": "„{field}“ darf nicht leer sein."},
    "app.validation.too_long": {"en": "“{field}” is too long.", "de": "„{field}“ ist zu lang."},
    "app.validation.unknown_quality": {
        "en": "Unknown quality. Allowed: entwurf.",
        "de": "Unbekannte Qualität. Erlaubt: entwurf.",
    },
    "app.validation.invalid_json": {"en": "Invalid JSON in the request.", "de": "Ungültiges JSON in der Anfrage."},
    "app.validation.too_large": {"en": "“{field}” can be at most {limit}.", "de": "„{field}“ darf höchstens {limit} sein."},
    "app.validation.too_small": {"en": "“{field}” must be at least {limit}.", "de": "„{field}“ muss mindestens {limit} sein."},
    "app.validation.invalid_value": {"en": "Invalid value for “{field}”.", "de": "Ungültiger Wert für „{field}“."},
    # Field names in validation errors
    "app.field.content": {"en": "Message", "de": "Nachricht"},
    "app.field.documents": {"en": "Documents", "de": "Dokumente"},
    "app.field.pinned": {"en": "Pinned", "de": "Angeheftet"},
    "app.field.thinking": {"en": "Thinking", "de": "Denken"},
    "app.field.idea": {"en": "Idea", "de": "Idee"},
    "app.field.prompt": {"en": "Description", "de": "Beschreibung"},
    "app.field.negative_prompt": {"en": "What the image should not show", "de": "Was das Bild nicht zeigen soll"},
    "app.field.preset": {"en": "Quality", "de": "Qualität"},
    "app.field.width": {"en": "Width", "de": "Breite"},
    "app.field.height": {"en": "Height", "de": "Höhe"},
    "app.field.seed": {"en": "Start number", "de": "Startzahl"},
    "app.field.parent_id": {"en": "Source job", "de": "Ausgangsauftrag"},
    "app.field.spaeter": {"en": "Create later", "de": "Später erstellen"},
    "app.field.strength": {"en": "Strength", "de": "Stärke"},
    "app.field.staerke": {"en": "Strength", "de": "Stärke"},
    "app.field.art": {"en": "Kind", "de": "Art"},
    "app.field.anzahl": {"en": "Count", "de": "Anzahl"},
    "app.field.faktor": {"en": "Factor", "de": "Faktor"},
    "app.field.anweisung": {"en": "Instruction", "de": "Anweisung"},
    "app.field.sterne": {"en": "Stars", "de": "Sterne"},
    "app.field.favorit": {"en": "Favorite", "de": "Favorit"},
    "app.field.name": {"en": "Name", "de": "Name"},
    "app.field.beschreibung": {"en": "Description", "de": "Beschreibung"},
    "app.field.title": {"en": "Title", "de": "Titel"},
    "app.field.limit": {"en": "Count", "de": "Anzahl"},
    "app.field.cursor": {"en": "Cursor", "de": "Cursor"},
    "app.field.language": {"en": "Language", "de": "Sprache"},
})
