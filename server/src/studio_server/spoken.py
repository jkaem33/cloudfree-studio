"""A text as a person would read it aloud, for the Piper voices.

eSpeak NG reads what stands there: "14. Juni" becomes two sentences, "18:30 Uhr" gets "Uhr" twice, "- 6 Decken" can begin
with "minus", "Nr. 5" is spelled, and the entries of a list run together. This writes such places out before `phonemes`
makes sounds of them. The rules know German and a little English; lists are the same in every language. A wrong reading is worse
than a clumsy one: where a place can mean something else (a version, a number of an invoice, an address), it stays as it is.
"""
import re
from collections.abc import Callable

_L = r"[^\W\d_]"  # a letter
Match = re.Match[str]


def spoken(text: str, language: str) -> str:
    """`language`: as the voice names it, such as "de" or "en-us"."""
    text = _lists(re.sub(r"[\u00a0\u202f]", " ", re.sub(r"\r\n?", "\n", text.replace(_HELD, ""))))
    rules = _GERMAN if language.startswith("de") else _ENGLISH if language.startswith("en") else []
    if not rules:
        return text
    addresses = _ADDRESS.findall(text)
    text = _ADDRESS.sub(_HELD, text)
    for pattern, said in rules:
        text = re.sub(pattern, said, text)
    kept = iter(addresses)
    return re.sub(_HELD, lambda _: next(kept), text)


_HELD = "\ue000"  # stands for an address while the rules work
_ADDRESS = re.compile(r"(?:https?://|www\.)[^\s<>\"]+|[\w.+-]{1,64}@[\w-]{1,64}(?:\.[\w-]{1,64})+"
                      r"|(?<![\w.])[\w-]{1,64}(?:\.[\w-]{1,64}){0,4}\.(?:de|com|org|net|eu|at|ch|info|io|pdf|docx?|xlsx?|txt|jpe?g|png|zip)(?![\w.-]*\w)(?:/[^\s<>\"]*)?")


_ENDS = re.compile(r"[.!?…:;,][\"'”“»)\]]*\s*$")  # a sentence or a clause ends here already
_ITEM = re.compile(r"[ \t]*(?:([-*+•·◦▪‣–—])|\d{1,3}[.)])[ \t]+(?=\S)")
_WANTS_NUMBER = re.compile(r"(?<!\w)(?i:am|im|vom|zu[mr]|beim|de[mnrs]|die|das|bis|ab|seit)[ \t]*$")


def _lists(text: str) -> str:
    """Each entry of a list is a sentence of its own, and so is a line above it. Nobody reads the signs in front aloud."""
    out: list[str] = []
    entry = False
    for line in text.split("\n"):
        item = _ITEM.match(line)
        if item and not item[1] and out and _WANTS_NUMBER.search(out[-1]):
            item = None  # "… am\n12. Mai …"
        # an entry goes on in the next line if that begins further in or with a small letter
        goes_on = bool(line.strip()) and (line[0] in " \t" or line[0].islower())
        entry, was = bool(item) or entry and goes_on, entry
        if out and (item or was and not entry) and out[-1].strip() and not _ENDS.search(out[-1]):
            out[-1] = out[-1].rstrip() + "."
        out.append(line[item.end():] if item and item[1] else line)
    if entry and not _ENDS.search(out[-1]):
        out[-1] = out[-1].rstrip() + "."
    return "\n".join(out)


def _sentence_ends(m: Match) -> str:
    """"." if the dot an abbreviation or a number ends with also ends the sentence: nothing follows in the line, or a word
    that sentences begin with."""
    after = _NEXT.match(m.string, m.end())
    return "." if after and (after[1] is None or after[1] in _STARTS) else ""


_NEXT = re.compile(r"[\"”“»)]*(?:[ \t]*(?:\n|$)|\s+[\"„“«(]?(\w+))")
# Hardly ever a noun, so "Wir kommen am 3. Danach …" is two sentences and "am 3. Tag" is none
_STARTS = set("""Ab Aber Alle Alles Als Also Am An Auch Auf Aus Außerdem Bei Beide Bis Bitte Da Dabei Dafür Danach Danke Dann Das
Dazu Dein Deine Dem Den Denn Der Deshalb Die Dies Diese Dieser Dieses Doch Dort Du Ein Eine Einige Er Es Falls Für Gestern Heute
Hier Ich Ihr Ihre Im In Ist Ja Jede Jeder Jedes Jetzt Kein Keine Man Mein Meine Mit Nach Nein Nicht Noch Nun Nur Ob Oder Ohne Sein
Seine Seit So Sie Sind Trotzdem Über Um Und Unser Unsere Unter Viele Vielen Vom Von Vor Wann Warum Was Weil Welche Wenn Wer Wie Wir
Wo Zu Zuerst Zum Zur Anschließend Dadurch Daher Damals Damit Daran Darauf Daraus Darin Darüber Darum Davon Davor Dort Ebenso Erst Etwa
Jedoch Nachdem Natürlich Schließlich Sobald Sogar Somit Später Während Zudem Zusätzlich
And But He If In It No Or She So That The Then They This We You""".split())


def _word(short: str, long: str) -> tuple[str, Callable[[Match], str]]:
    """An abbreviation with its dots, as the word it stands for. It can also begin a sentence, but "Max." is a name."""
    first = f"[{short[0]}{short[0].upper()}]" if short != r"max\." else "m"
    return rf"(?<![\w.@/-]){first}{short[1:]}(?![a-zß-ÿ])", lambda m: long + _sentence_ends(m)


def _before(short: str, long: str) -> tuple[str, Callable[[Match], str]]:
    """The same for one that something always follows, also in the next line: its dot ends no sentence."""
    return _word(short, long)[0], lambda m: long + ("" if re.compile(r"[ \t]*\n?[ \t]*\S").match(m.string, m.end()) else ".")


# ---------- German ----------

_ONES = ("null eins zwei drei vier fünf sechs sieben acht neun zehn elf zwölf dreizehn vierzehn fünfzehn sechzehn siebzehn "
         "achtzehn neunzehn").split()
_TENS = "zwanzig dreißig vierzig fünfzig sechzig siebzig achtzig neunzig".split()
_STEMS = {1: "erst", 3: "dritt", 6: "sext", 7: "siebt", 8: "acht"}  # eSpeak NG reads "sechsten" as "sechs Teen"
_MONTHS = "Januar Februar März April Mai Juni Juli August September Oktober November Dezember".split()
_SHORT_MONTHS = {name[:3]: name for name in _MONTHS} | {"Sept": "September", "Mrz": "März"}
_DAYS = dict(zip("Mo Di Mi Do Fr Sa So".split(), "Montag Dienstag Mittwoch Donnerstag Freitag Samstag Sonntag".split(), strict=True))
# Words that give the number behind them the ending "-en", and "der" does so behind a word of the second list
_DATIVE = set("am im vom zum zur beim dem den des einem einen einer jedem jeden bis ab seit vor nach spätestens einschließlich zwischen auf für per mit gegen".split())
_NEUTER = set("""Mal Kind Auto Haus Buch Jahr Spiel Tor Rad Zimmer Bild Glas Stück Kapitel Semester Gleis Treffen Gespräch Problem Beispiel Angebot
Konto Paket Quartal Halbjahr Date Team Ei Bier Bett Fahrrad Gericht Geschoss Obergeschoss Stockwerk Viertel Drittel Ziel Thema Lied Album""".split())
# The same in longer words ("Länderspiel"), and endings that hardly ever belong to a "der" word
_NEUTER_END = re.compile(r"(?i:(?:kind|haus|buch|jahr|spiel|zimmer|bild|glas|stück|treffen|gespräch|angebot|konto|paket|geschoss|viertel|album|schreiben|gutachten"
                         r"|verfahren|rennen|essen|vorhaben|leben|opfer|fenster|foto|video|projekt|formular|gerät|tier|land|modell|urteil|tor(?<!motor)(?<!ktor)(?<!itor)"
                         r"|nis|(?<!mo)(?<!konsu)(?<!ze)ment|lein|(?<!ku)(?<!kno)(?<!ra)chen|(?<![aä])(?<!irrt)(?<!kons)(?<!reicht)um|(?<!l)(?<!r)ing))")
# A verb in front of "der": "Kommt der 2. Bus?"
_VERBS = set("""Kommt Hat Wird Wurde Kann Konnte Muss Soll Darf War Geht Ging Fährt Hält Beginnt Steht Gilt Liegt Fällt Findet Startet Endet Läuft Bleibt
Passt Reicht Klappt Folgt Fehlt Gewinnt Spielt Kostet""".split())
_BEFORE_DER = set("in an auf aus bei mit nach seit von vor zu während hinter neben über unter zwischen ab innerhalb außerhalb".split())
_UNITS = {  # one, more
    "km/h": "ein Kilometer pro Stunde", "km²": "ein Quadratkilometer", "km": "ein Kilometer", "m²": "ein Quadratmeter",
    "qm": "ein Quadratmeter", "m³": "ein Kubikmeter", "m": "ein Meter", "cm": "ein Zentimeter", "mm": "ein Millimeter",
    "kg": "ein Kilogramm", "g": "ein Gramm", "mg": "ein Milligramm", "l": "ein Liter", "ml": "ein Milliliter", "°C": "ein Grad",
    "kW": "ein Kilowatt", "kWh": "eine Kilowattstunde/n", "GB": "ein Gigabyte", "MB": "ein Megabyte", "TB": "ein Terabyte",
    "h": "eine Stunde/n", "Std.": "eine Stunde/n", "min": "eine Minute/n", "Min.": "eine Minute/n", "Sek.": "eine Sekunde/n",
    "€": "ein Euro", "EUR": "ein Euro", "Euro": "ein Euro", "Uhr": "ein Uhr",
}


def _cardinal(number: int) -> str:
    """Below 100, with a gap where eSpeak NG stumbles over one long word."""
    if number < 20:
        return _ONES[number]
    tens, ones = divmod(number, 10)
    return (f"{'ein' if ones == 1 else _ONES[ones]}und " if ones else "") + _TENS[tens - 2]


def _ordinal(number: str, ending: str) -> str:
    n = int(number)
    if n >= 100:
        return ("" if n < 200 else _ONES[n // 100]) + "hundertst" + ending
    return _STEMS.get(n, _cardinal(n) + ("t" if n < 20 else "st")) + ending


def _date(m: Match) -> str:
    """"am 3.5." and "3.5.2027" as "3. Mai 2027"."""
    before, day, month, year = m.groups()
    if not (1 <= int(day) <= 31 and 1 <= int(month) <= 12):
        return m[0]
    return f"{before or ''}{day}. {_MONTHS[int(month) - 1]}" + (f" {year}" if year else _sentence_ends(m))


def _dates(m: Match) -> str:
    """"24.07. - 06.09.2027", "vom 10.-12.5.", "am 30.4./1.5.": with the names of the months and the word between them."""
    before, one, month, year, to, two, last, end = m.groups()
    dative = (before or "").strip().lower() in _DATIVE
    clear = dative or bool(end) or len(last) == 2 and len(two) == 2 or int(two) > 12 or int(one) > 12
    if not (clear and 1 <= int(one) <= 31 and 1 <= int(month or 1) <= 12 and 1 <= int(two) <= 31 and 1 <= int(last) <= 12) or re.search(_CHAPTER, before or ""):
        return m[0]
    first = f"{one}." + (f" {_MONTHS[int(month) - 1]}" if month else "") + (f" {year}" if year else "")
    to = "bis" if to.strip() in ("-", "–", "bis") else "und am" if dative and month else "und"
    return f"{before or ''}{first} {to} {two}. {_MONTHS[int(last) - 1]}" + (f" {end}" if end else _sentence_ends(m))


_CHAPTER = r"(?i:kapitel|abschnitte?|punkte?|ziffern?|version|teile?|artikel|nummer|aufgaben?)\s$"


def _in_month(m: Match) -> str:
    """"am 3. und 4. Mai", "14./15. Juni", "1. März": every number in front of a month."""
    before = (m["before"] or "").lower()
    ending = "en" if before in _DATIVE else "e" if before == "der" else "er"
    row = re.sub(r"\s*/\s*", " und ", re.sub(r"\s*[–-]\s*", " bis ", m["days"]))
    said = []
    for part in row.split():
        ending = "en" if part in _DATIVE and ending != "er" else ending
        said.append(_ordinal(part.rstrip(".,"), ending) + part.partition(".")[2] if part[0].isdigit() else part)
    month = m["month"].rstrip(".")
    return f"{m['before'] or ''}{m['space']}{' '.join(said)} {_SHORT_MONTHS.get(month, month)}{_sentence_ends(m) if m['month'] != month else ''}"


_OWN = r"(?:mein|dein|sein|ihr|unser|euer|eur|kein)"


def _rank(m: Match) -> str:
    """"im 3. Stock", "die 2. Klasse". Without such a word in front the number may be anything."""
    word, before, end = m["word"].lower(), (m["before"] or "").strip(), _sentence_ends(m)
    own = re.fullmatch(rf"{_OWN}(e[mnrs]?)?", word)  # "mein", "unsere": like "ein", "eine"
    dative = word in _DATIVE or bool(own and own[1] and own[1] != "e") or word == "der" and (
        before.lower() in _BEFORE_DER or before[:1].isupper() and before not in _STARTS and before not in _VERBS)
    if end and (word in ("die", "eine", "einer") or own or word == "der" and dative):
        return m[0]  # "Er hat eine 2."
    noun = re.compile(r"\s+(\w+)").match(m.string, m.end())
    bare = word == "ein" or own and not own[1]
    ending = "en" if dative else "e" if not bare else "es" if noun and (noun[1] in _NEUTER or _NEUTER_END.search(noun[1])) else "er"
    row = re.sub(r"\s*/\s*", " und ", re.sub(r"\s*[–-]\s*", " bis ", m["numbers"]))
    return f"{m['before'] or ''}{m['word']}{m['space']}" + re.sub(r"(\d+)\.", lambda n: _ordinal(n[1], ending), row) + end


def _clock(m: Match) -> str:
    hour, minute = int(m[1]), int(m[2])
    return f"{'ein' if hour == 1 else hour} Uhr" + (f" {minute}" if minute else "")


# In front of "18 h" it is a time of day. "ab", "bis", "von" and a day can also say how long: see _hours
_AT = (r"um|gegen|Beginn|Uhrzeit|Ende|Einlass|Abfahrt|Ankunft|Anpfiff|Start|Treffpunkt|geöffnet|offen|Öffnungszeiten|Sprechzeiten"
       r"|ab|bis|von|(?:Mon|Diens|Donners|Frei|Sams|Sonn)tags?|Mittwochs?")
_LONG = r"ver|läng|lang|spät|früh|kürz|mehr|zurück|nach|vor|pro|je|am Tag|täglich|Laufzeit|Fahrt|Arbeit|Schlaf|Pause|gearbeitet|geschlafen"
_LASTS = re.compile(r"(?i:dauer|laufzeit|fahrzeit|arbeitszeit|akku|batterie|hält|reicht|läuft|pause|park|frist)[^.!?\n]*$")


def _hours(m: Match) -> str:
    """"ab 18 h" and "Mo 9-12 h" are times of day, "Montag 8 h" and "Akku bis 18 h" say how long."""
    word, one, two = m["word"].strip(" :,").lower(), m["one"], m["two"]
    latest = int(re.split("[:.]", two or one)[0])
    if word in ("ab", "bis", "von") and (latest < 7 or word == "von" and not two or _LASTS.search(m.string, max(0, m.start() - 60), m.start())):
        return m[0]
    if re.search("tags?$|^mittwoch", word) and not two and latest < 13:
        return m[0]
    return m["word"] + " bis ".join(f"{t.replace('.', ':') if ':' in t or '.' in t else t + ':00'} Uhr" for t in (one, two) if t)


def _lasts(m: Match, unit: str, part: str) -> str:
    """"2:05 Stunden", "in 1:58,40 Min.": eSpeak NG would say "zwei Uhr null fünf Stunden"."""
    end = _sentence_ends(m) if m[0].endswith(".") else ""
    if m[1] == "0":
        return f"{m[2].removeprefix('0')} {part}n{end}"
    one = "einer" if _WITH.search(m.string, max(0, m.start() - 20), m.start()) else "eine"
    return (f"{one} {unit}" if m[1] == "1" else f"{m[1]} {unit}n") + ("" if m[2] == "00" else f" {m[2].removeprefix('0')}") + end


def _result(m: Match) -> str:
    """"endet 18:30" is a time of day, "endete mit 31:28" and "Das Spiel endete 21:18" are results."""
    clock = int(m["one"]) < 24 and len(m["two"]) == 2 and int(m["two"]) < 60
    if clock and not m["by"] and m["word"].lower().startswith("endet"):
        if m["word"].lower() == "endet " or not re.compile(r"(?i:spiel|partie|match|finale|derby|begegnung|duell)[^.!?\n]*$").search(m.string, max(0, m.start() - 80), m.start()):
            return m[0]
    return f"{m['word']}{m['by']}{m['one']} zu {m['two']}"


def _half(m: Match) -> str:
    """"31:28 (15:14)", but not a train at "14:05 (14:12)"."""
    if m[2] == ":" and not (int(m[4]) < int(m[1]) and int(m[5]) < int(m[3])) and len(m[3]) == 2:
        return m[0]
    return f"{m[1]} zu {m[3]} ({m[4]} zu {m[5]})"


def _frau(m: Match) -> str:
    """"Fr. Müller", but not in "Do. Chor, Fr. Turnen"."""
    near = m.string[max(0, m.start() - 150):m.start()] + m.string[m.end():m.end() + 150]
    return m[0] if re.search(r"(?<!\w)(?:Mo|Di|Mi|Do|Sa|So)(?:\.|:|[ -]\d|[–-])", near) else "Frau"


def _money(m: Match) -> str:
    euros, cents = m[1], int(m[2])
    if euros == "0":
        return f"{cents} Cent"
    return f"{'ein' if euros == '1' else euros} Euro" + (f" {cents}" if cents else "")


# "§ 100g", "Klassen 5g und 7h", "die 5g", "Lindenweg 5g"
_NO_UNIT = re.compile(r"(?:§|(?<!\w)(?:Klassen?(?: \d{1,2}[a-z](?:,| und| oder| bis|/))*|Nr\.|Nummer|Abs\.|Absatz|Art\.|Artikel|Rn\.|Aufgabe)"
                      r"|(?i:straße|weg|platz|allee|gasse))\s*$")
_STREET = re.compile(r"(?i:(?<!he)ring|damm|ufer|steig|graben|chaussee|wall) $")
_PLACE = re.compile(r"(?i:hang|hof|markt|berg) $")  # "Bahnhof 2h" is a way, "Am Hang 7g" an address


def _unit(m: Match) -> str:
    here = max(0, m.start() - 40), m.start()
    if m[2] in "ghml" and _NO_UNIT.search(m.string, *here):
        return m[0]
    if m[0] == m[1] + m[2] and m[2] in "gh":  # without a space it can be a class or a house
        after = m.string[m.end():m.end() + 9]
        if (re.match(r",? \d{5} ", after) or _STREET.search(m.string, *here) or m[2] == "g" and _PLACE.search(m.string, *here)
                or re.fullmatch(r"[5-9]|1[0-3]", m[1]) and re.compile(rf"(?<!\w)(?i:der{'|die' * (m[2] == 'g')}) $").search(m.string, *here) and not re.match(r" [A-ZÄÖÜ]", after)):
            return m[0]
    one, _, more = _UNITS[m[2]].partition("/")
    # "nach einer Stunde", "in einem Kilometer", but "nach ein Uhr" and "in ein Euro-Münzen"
    if m[1] == "1" and m[2] != "Uhr" and m.string[m.end():m.end() + 1] != "-" and _WITH.search(m.string, *here):
        one = one.replace("eine ", "einer ").replace("ein ", "einem ")
    return (one if m[1] == "1" else f"{m[1]} {one.split(' ', 1)[1]}{more}") + (_sentence_ends(m) if m[2].endswith(".") else "")


_WITH = re.compile(r"(?<!\w)(?i:in|nach|vor|seit|mit|von|bei|aus|zu|innerhalb von|binnen) $")


def _span(to: str) -> Callable[[Match], str]:
    """"3-4 Eier" and "100-200 €", but not "Rechnung 2025-118", "Boeing 737-800" or "3-1 gewonnen"."""
    def said(m: Match) -> str:
        first, last = int(m[1]), int(m[2])
        if _PHONE.search(m.string, max(0, m.start() - 40), m.start()):
            return m[0]
        years = 1800 < first < last < first + 100 and last < 2200
        return f"{first} {to} {last}" if first < last and (last < 100 or years or m[3]) else m[0]
    return said


def _dash(to: str) -> tuple[str, Callable[[Match], str]]:
    """"1914–1918" and "10 – 15 Minuten". With spaces it can be a pause or a minus: "Unfall auf der A 5 – 3 Verletzte"."""
    def said(m: Match) -> str:
        if m[2] == "–":
            if re.match(r"0\d\d", m[1]) or m[1].isdigit() and m[3].isdigit() and not (
                    int(m[1]) < int(m[3]) or len(m[1]) == 4 and len(m[3]) == 2 and m[1][2:] < m[3] or to == "to" and int(m[1]) < 200):
                return m[0]  # "030–123456", "Rechnung 2027–118"; but "1914–18", and "won 3–1"
            if _PHONE.search(m.string, max(0, m.start() - 40), m.start()):
                return m[0]
        else:
            first, last = (float(re.sub(r"[.,:]\d{1,2}$", "", number).replace(".", "").replace(",", "").replace(":", "")) for number in (m[1], m[3]))
            if not first < last <= 10 * max(first, 1) or re.match(r"0\d", m[1]):
                return m[0]
        return f"{m[1]} {to} {m[3]}"
    return r"(?<![\d.,:])(?<!\d–)(\d+(?:[.,:]\d+){0,4})(–| ?– ?)(\d+(?:[.,:]\d+){0,4})(?!\d|–\d)", said


# "Telefon 555-1234", "0841 12-34", "+49 841 12-34"
_PHONE = re.compile(r"(?<!\w)(?i:Tel(?:efon(?:nummer)?)?|Fax|Handy|Mobil|Rechnung|phone|call|dial|invoice)\b[^\d\n]{0,25}$|(?<![\w.,:])(?:\(?0|\+)\d[\d ()/-]{1,16}[ /-]$")


def _rising(m: Match) -> str:
    """"15 - 25 km/h", "10.000-15.000 €", "10,00 € - 20,00 €"; "100 € - 20 €" takes something away."""
    first, last = (float(number.replace(".", "").replace(",", ".")) for number in (m[1], m[3]))
    return f"{m[1]}{m[2]} bis " if first < last <= 10 * max(first, 1) else m[0]


def _per(m: Match) -> str:
    """"je kg", "3 €/m²": the unit without a number."""
    return (m[1] if m[1].endswith(" ") else f"{m[1]} pro ") + _UNITS[m[2]].partition("/")[0].split(" ", 1)[1] + (_sentence_ends(m) if m[2].endswith(".") else "")


_UNIT = "|".join(map(re.escape, sorted(_UNITS, key=len, reverse=True)))
_NUMBER = r"(?:\d{1,3}(?:\.\d{3})+|\d{1,5})(?:,\d{1,3})?"
_MEASURE = rf"(?:[€%]|(?:{_UNIT}|Minuten|Stunden|Tagen?|Wochen?|Monaten?|Jahren?|Gramm|Metern?|Kilometern?|Seiten|Personen|Prozent|Grad)(?![\w²³/]))"
_MONTH = rf"(?:{'|'.join(_MONTHS)}|(?:{'|'.join(_SHORT_MONTHS)})\.)(?!\w)"
_DAY = "|".join(_DAYS)
_RANK = rf"(?i:der|die|das|dem|den|des|[ai]m|ins|vom|zu[mr]|beim|ein(?:e[mnrs]?)?|jede[mnrs]?|{_OWN}(?:e[mnrs]?)?)"
_HOUR = r"(?:[01]?\d|2[0-3]|24(?![:.](?!00)))"
_GERMAN = [
    (r"((?:§|Abs\.) ?\d+[a-z]?) S\.(?= ?\d)", r"\1 Satz"),
    (r"(?<![\w.,-])1 ?(Mio|Mrd)\.", lambda m: f"{'einer' if _WITH.search(m.string, max(0, m.start() - 20), m.start()) else 'eine'} {'Million' if m[1] == 'Mio' else 'Milliarde'}{_sentence_ends(m)}"),
    (r"(?<!\w)Fr\.(?= (?:Dr\.|Prof\.|[A-ZÄÖÜ][a-zäöüß]))", _frau),
    *(_before(short, long) for short, long in {
        r"z\. ?B\.": "zum Beispiel", r"d\. ?h\.": "das heißt", r"bzw\.": "beziehungsweise", r"bspw\.": "beispielsweise", r"ca\.": "zirka",
        r"vgl\.": "vergleiche", r"ggf\.": "gegebenenfalls", r"max\.": "maximal", r"mind\.": "mindestens", r"geb\.": "geboren",
        r"Dr\.": "Doktor", r"Prof\.": "Professor", r"Hr\.": "Herr", r"Tel\.": "Telefon", r"Nr\.": "Nummer", r"Abs\.(?= ?\d)": "Absatz",
        r"Art\.(?= ?\d)": "Artikel", r"Kap\.(?= ?\d)": "Kapitel", r"S\.(?= ?\d)": "Seite",
    }.items()),
    (r"(?<=\d) ?St\.(?= [A-ZÄÖÜ])", " Stück"), (r"(?<!\w)St\.(?= [A-ZÄÖÜ])", "Sankt"),
    *(_word(short, long) for short, long in {
        r"u\. ?a\.": "unter anderem", r"z\. ?T\.": "zum Teil", r"i\. ?d\. ?R\.": "in der Regel", r"u\. ?U\.": "unter Umständen",
        r"o\. ?Ä\.": "oder Ähnliches", r"u\. ?Ä\.": "und Ähnliches", r"v\. ?Chr\.": "vor Christus", r"n\. ?Chr\.": "nach Christus",
        r"evtl\.": "eventuell", r"inkl\.": "inklusive", r"zzgl\.": "zuzüglich", r"usw\.": "und so weiter", r"Str\.": "Straße",
        r"Jh\.": "Jahrhundert", r"Mio\.": "Millionen", r"Mrd\.": "Milliarden",
    }.items()),
    (rf"(?<={_L})(?<!illu)(?<!egi)str\.(?![a-zß-ÿ])", lambda m: "straße" + _sentence_ends(m)),
    (rf"(?<!\w)({_DAY})\.? ?[–-] ?({_DAY})(?!\w)(\.?)", lambda m: f"{_DAYS[m[1]]} bis {_DAYS[m[2]]}{_sentence_ends(m) if m[3] else ''}"),
    (rf"(?<!\w)({_DAY})\.,? (?=\d)(?!(?<=Fr\. )\d+(?:\.[–—-]|[.,]\d\d(?!\s?(?:[\d.–-]|Uhr))))", lambda m: f"{_DAYS[m[1]]}, "),  # not francs
    (rf"((?<!\w)(?:[Jj]e|[Pp]ro) |€|(?<![^\W\d])(?:Euro|EUR|Cent|ct))(?:(?<! )\s?/\s?|(?<= ))({_UNIT})(?![\w²³/-])", _per),
    # Dates first, before another rule takes their dots. Without a year only behind a word: "1.2." can be a chapter. A year of
    # two digits needs such a word as well or two digits everywhere: "Python 3.11.12"
    (rf"(?<![\w.,])(?:({_L}+\s)(?<!ersion ))?(\d{{1,2}})\. ?(?:(\d{{1,2}})\. ?(\d{{4}})?)?( ?[–/-] ?| bis | und )(\d{{1,2}})\. ?(\d{{1,2}})\.(?: ?(\d{{4}}))?(?![\d.]*\d)", _dates),
    (r"(?<![\d.,])(?<!ersion )()(\d{1,2})\. ?(\d{1,2})\. ?(\d{4})(?![\d.]*\d)", _date),
    (r"(?<![\w.,])(?<!ersion )()(\d\d)\.(\d\d)\.(\d\d)(?![\d.]*\d)", _date),
    (rf"(?i:(\bvom \d{{1,2}}\. ?(?:\d{{1,2}}\.(?:\d{{4}}|\d\d)?|{_MONTH}(?: \d{{4}})?)))\s?[–-]\s?(?=\d{{1,2}}\. ?(?:\d{{1,2}}\.|{_MONTH}))", r"\1 bis "),
    (r"(?i:(\bam \d{1,2}\. ?\d{1,2}\. und )(?=\d{1,2}\. ?\d{1,2}\.(?!\d)))", r"\1am "),
    (r"(?i:(\b(?:am|ab|bis|vom|zum|seit|de[mnr]|spätestens|einschließlich) |tag, ))(\d{1,2})\. ?(\d{1,2})\.(\d\d)?(?!\d)", _date),
    (rf"(?:(?<!\w)(?P<before>{_L}+))?(?P<space>\s{{0,3}}[*_]{{0,3}})(?<![\d.,])(?P<days>\d{{1,2}}\.(?:(?:\s?[/–-]\s?|\s(?:und|oder|bis|bis zum)\s|,\s)\d{{1,2}}\.){{0,9}})"
     rf"\s?(?P<month>{_MONTH})", _in_month),
    (rf"(?P<before>(?<!\w){_L}+\s+)?(?<!\w)(?P<word>{_RANK})(?P<space>\s)(?P<numbers>[1-9]00\.|\d{{1,2}}\.(?:(?:\s?[/–-]\s?|\s(?:und|oder|bis|bis zum)\s|,\s)\d{{1,2}}\.){{0,9}})(?=\s|$)", _rank),
    # "1995" is "neunzehnhundert 95" as a year, but not as a number of things
    (rf"(?P<before>(?<!\w)(?:{'|'.join(_MONTHS)}|Jahre?[ns]?|Anfang|Mitte|Ende|[Ss]eit|Sommer|Herbst|Winter|Frühjahr|Frühling) )"
     rf"(?P<century>1[1-9])(?P<year>\d\d)(?![\d.,:]*\d|\s?[€%])",
     lambda m: f"{m['before']}{_ONES[int(m['century'])]}hundert" + (f" {int(m['year'])}" if int(m["year"]) else "")),
    (r"(?<!\w)(1[1-9])([1-9]0)er(?!\w)", lambda m: f"{_ONES[int(m[1])]}hundert {_cardinal(int(m[2]))}er"),
    # "8.30-12.00 Uhr": the dot of every time in a row
    (rf"(?<![\d.,:])(?<!\b[Aa]m )(?<!\bde[nm] )(?<!ersion )({_HOUR})\.([0-5]\d)(?=(?:(?:\s?[–/-]\s?|, ?|\s(?:bis|und|oder|sowie)\s){_HOUR}[.:][0-5]\d){{1,5}}\s?Uhr\b)", r"\1:\2"),
    (rf"(?<![\d.,:/–-])(?<![–-] )({_HOUR}:[0-5]\d)\s?[–-]\s?(?={_HOUR}:[0-5]\d(?!\d|:\d|\s?[–-]\s?\d))", r"\1 bis "),
    # "9 – 18 Uhr", "1914–1918", "3-4 Eier"
    (rf"(?<![\d.,:/-])({_HOUR}(?:[:.]\d\d)?(?:\s?Uhr)?)\s?[–-]\s?(?={_HOUR}(?:[:.]\d\d)?\s?Uhr)", r"\1 bis "),
    (rf"(?<![\w.,:/–-])(?<![A-ZÄÖÜ] )({_NUMBER})()(?: - |-)(?=({_NUMBER})\s?{_MEASURE})", _rising),
    (rf"(?<![\w.,:/–-])({_NUMBER})(\s?(?:{_UNIT}|%))\s?[–-]\s?(?=({_NUMBER})\2(?![\w²³/]))", _rising),
    _dash("bis"),
    (rf"(?<![\w.,/-])([1-9]\d{{0,3}})-([1-9]\d{{0,3}})(?=\s?(?:([€%]|(?:{_UNIT}|Minuten|Stunden|Tagen?|Jahren?|Gramm|Metern?|Kilometern?|Seiten|Personen|Prozent|Grad)(?![\w²³/]))|{_L}))", _span("bis")),
    # results and scales, which look like a time
    (rf"(?i:(?P<word>\b(?:Maßstab|{_L}*verhältnis|Verdünnung|gewinnt|gewinnen|gewann|siegte?|verliert|verlor|führt|führte|endete?|Endstand:?|Halbzeit|Ergebnis:?|steht es"
     rf"|(?:schlägt|schlug|besiegte?n?)(?: [\w.]+){{1,3}}?) )(?P<by>(?:von |mit |im )?))(?P<one>\d{{1,3}}):(?P<two>\d{{1,3}})(?![\d:]|,\d|\s?Uhr| vor\b)", _result),
    (r"(?<![\d:.,])(\d{1,3}):(\d{1,3})(?=[ -](?:Stimmen|Sieg|Siege|Führung|Niederlage|Erfolg|Toren?)\b)", r"\1 zu \2"),
    (r"(?<![\d:.,])1:(\d{1,4})(?= (?:(?:mit|in) (?:\w+ ){1,3})?(?:verdünn|misch|gemischt))", r"1 zu \1"),
    (r"(?<![\d:.,])(\d{1,3})( zu |:)(\d{1,3}) \((\d{1,2}):(\d{1,2})\)", _half),
    (rf"(?P<word>(?<!\w)(?<!\d )(?i:{_AT})[:,]? )(?P<one>{_HOUR}(?:[:.][0-5]\d)?)(?: ?h)?(?:(?: ?[–-] ?| bis )(?P<two>{_HOUR}(?:[:.][0-5]\d)?))? ?h\b(?! (?:{_LONG}))", _hours),
    (r"(?<![\d:.,])(\d{1,2}):([0-5]\d)\s?(?:Std\.?|Stunden?)(?!\w)", lambda m: _lasts(m, "Stunde", "Minute")),
    (r"(?<![\d:.,])(\d{1,3}):([0-5]\d(?:,\d+)?)(?:\s?(?:[Mm]in\.?|Minuten?)(?!\w)|(?= lang\b))", lambda m: _lasts(m, "Minute", "Sekunde")),
    (rf"(?<![\d:.,])({_HOUR}):([0-5]\d)(?!\d|:\d|,\d)(?!\s?(?:Std|Stunden|[Mm]in|h\b))(?:\s?Uhr\b)?", _clock),
    (rf"(?<![\d:.,])({_HOUR})\.([0-5]\d)\s?Uhr\b", _clock),
    (r"(?<![\w.,])([1-9]\d*(?:,\d+)?)\s?[x×](?=\s?\d|\s|$)(?!\s?[=+·]|\s?[–-]\s?[\dxyz])\s?", r"\1 mal "),
    # eSpeak NG says "minus" only in front of a digit, and "-1 €" loses it
    (r"(?<![^\s(:])(?<!\d )[-−–](?=\d)", "minus "),
    (r"(?<![\d.,])(\d[\d.]*),(\d\d)\s?(?:€|EUR\b|Euro\b)", _money),
    (rf"(?<![\w.,:])(\d[\d.]*(?:,\d+)?)\s?({_UNIT})(?![\w²³/])", _unit),
]

# ---------- English ----------

_AMOUNT = r"(?i:(?!\s?(?:[kmb]\b|bn\b|[mbtr]+illion|thousand)))"  # "$5M" and "$1.25 million" stay
_SUM = r"\d+(?:,\d{3})*(?:\.\d\d)?"


def _dollars(m: Match) -> str:
    """"$5-10" and "$50 – $100"."""
    one, two, many = m[1], m[5], m[6] or ""
    if not float(one.replace(",", "")) < float(two.replace(",", "")):
        return m[0]
    return f"${one} to ${two}" if "." in one + two and not many else f"{one} to {two}{many} dollars"


def _kind(m: Match) -> bool:
    """"a $100 gift card", but not "the $100 you owe me"."""
    return bool(re.compile(r"(?<!\w)(?i:an?|the|this|that|your|my) $").search(m.string, max(0, m.start() - 8), m.start())
                and re.compile(r" (?!(?:an?|and|or|per|to|for|in|on|from|is|was|off|each|more|less|at|by|with|of|if|when|but|as|you|i|we|he|she|they|it|that|which|who|will|has|\w+ed|spent|paid)\b)[a-z]+").match(m.string, m.end()))


_ENGLISH = [
    (r"(?<!\w)Ms\.?(?=\s[A-Z])", "Miz"),
    (r"(?<!\w)(Dr|Mr|Mrs|Prof|St|Gen|Sen)\.(?=\s([A-Z]\w*))", lambda m: m[0] if m[1] == "St" and m[2] in _STARTS else m[1]),
    (r"(?<!\w)(?<!\bsaid )(?<!\bsay )(?<!\bsays )(?<!\banswered )[Nn]o\.(?= ?\d+(?!\d| (?:seconds|minutes|hours|days|weeks|months|years|times|people|of)\b))", "number"),
    _before(r"approx\.", "approximately"), _before(r"vs\.", "versus"),
    (r"(?<![\d:.,/–-])(?<![–-] )((?:1?\d|2[0-3])(?::[0-5]\d)?(?i:\s?[ap]\.?m\b\.?)?)\s?[–-]\s?(?=(?:1?\d|2[0-3])(?::[0-5]\d)?(?i:\s?[ap]\.?m\b))", lambda m: m[1].replace(":00", "") + " to "),
    (r"(?<![\d:.,/–-])(?<![–-] )((?:[01]?\d|2[0-3]):[0-5]\d)\s?[–-]\s?(?=(?:[01]?\d|2[0-3]):[0-5]\d(?!\d|:\d|\s?[–-]\s?\d))", r"\1 to "),
    (r"(?<![\d:.,])(1?\d|2[0-3]):00(?!\d|:\d)(?=(?i:\s?[ap]\.?m\b))", r"\1"),
    (r"(?<![\d:.,])(0?[1-9]|1\d|2[0-3]):00(?!\d|:\d|[.,]\d|-)(?!\s?(?:min|hours?\b|h\b|long\b|mark\b))",
     lambda m: f"{int(m[1])} o'clock" if int(m[1]) < 13 else f"{int(m[1]) - 12} pm"),
    (r"(?<![\d:.,])(1?\d|2[0-4]):0([1-9])(?![\d:])", r"\1 oh \2"),
    (rf"(?<![A-Za-z])\$({_SUM})(?:([–-])(\$?)| [–-] (\$))({_SUM})(?![\d,.]*\d|%|-\w)(\s?(?:million|billion|trillion|thousand)\b)?(?!\s?(?i:[kmb]|bn)\b)", _dollars),
    (rf"(?<![A-Za-z])\$(\d+(?:,\d{{3}})*)\.(\d\d)(?!\d){_AMOUNT}", lambda m: f"{m[1]} dollar{'s' * (m[1] != '1' and not _kind(m))}" + (f" {int(m[2])}" if int(m[2]) else "")),
    (rf"(?<![A-Za-z])\$(\d+(?:,\d{{3}})*)(?![\d,.]*\d){_AMOUNT}", lambda m: f"{m[1]} dollar{'s' * (m[1] != '1' and not _kind(m))}"),
    _dash("to"),
    (r"(?<![\w.,/-])([1-9]\d{0,3})-([1-9]\d{0,3})(?=\s?(?:(%|(?:minutes|hours|days|years|people|pages|percent|miles|km|kg|g|ml)\b)|[a-z]))", _span("to")),
]
