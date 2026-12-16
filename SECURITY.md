# Sicherheit

## Modell

Cloudfree Studio ist für **einen Menschen an einem Mac** gebaut. Es gibt bewusst keinen Login; Schutz entsteht dadurch, dass nichts von außen erreichbar ist:

- Der Server lauscht nur auf `127.0.0.1` und `::1`. Andere Adressen bricht der Start ab (`STUDIO_HOST`).
- Anfragen mit fremdem `Host`-Header werden mit 421 abgewiesen, Anfragen fremder Webseiten (Origin/`Sec-Fetch-Site`) mit 403 – so kann keine Webseite im Browser Studio fernsteuern.
- Zur Laufzeit gibt es keine Netzverbindungen: Hugging-Face- und Transformers-Offline-Modus sind erzwungen, die Bild-Engine läuft mit `--offline --no-download-missing`, ein Selbsttest meldet unerwartete Verbindungen.
- Die Bild-Engine wird per sha256 geprüft, Modelldateien über ein Manifest.
- Dateien aus Chats, Dokumenten und Wissens-Ordnern gelten als nicht vertrauenswürdig: Text daraus kann keine Bildaufträge auslösen, nur Vorschläge, die der Mensch bestätigt.

Nicht im Modell: andere Benutzer oder Schadsoftware auf demselben Mac. Wer lokal Code ausführen kann, kann auch Studio benutzen.

## Lücke melden

Bitte **kein öffentliches Issue**. Nutze stattdessen die private Meldung über GitHub: *Security → Report a vulnerability* in diesem Repository. Beschreibe, was passiert, wie es sich nachstellen lässt und welche Version (`git rev-parse --short HEAD`) betroffen ist. Du bekommst innerhalb von 14 Tagen eine Antwort.
