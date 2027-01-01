"""What the Piper voices read: dates, times, lists and abbreviations written out, and everything else left as it is."""
import time

import pytest

from studio_server import phonemes
from studio_server.spoken import spoken

GERMAN = {
    # lists
    "Bitte mitbringen:\n- 6 Decken\n- Brot und\n  Butter\nDanke!": "Bitte mitbringen:\n6 Decken.\nBrot und\n  Butter.\nDanke!",
    "Einkauf\n\u2022 Milch\n\nBis bald": "Einkauf.\nMilch.\n\nBis bald",
    "1. Brot kaufen\n2. Milch holen.": "1. Brot kaufen.\n2. Milch holen.",
    # dates
    "Das Treffen ist am 14. Juni 2027 um 18:30 Uhr.": "Das Treffen ist am vierzehnten Juni 2027 um 18 Uhr 30.",
    "Vom 3. bis 5. Mai": "Vom dritten bis fünften Mai",
    "am 3. und 4. Okt. offen": "am dritten und vierten Oktober offen",
    "14./15. Juni, der 21. Juni": "vierzehnter und fünfzehnter Juni, der einund zwanzigste Juni",
    "am 14.06.2027 und bis 31.12. Danach nicht": "am vierzehnten Juni 2027 und bis einund dreißigsten Dezember. Danach nicht",
    "seit 1. Mai 1995, im Jahr 1848, die 1950er": "seit ersten Mai neunzehnhundert 95, im Jahr achtzehnhundert 48, die neunzehnhundert fünfziger",
    "Mo–Fr 8:00-12:15 Uhr": "Montag bis Freitag 8 Uhr bis 12 Uhr 15",
    "um 1:05 oder 18.30 Uhr": "um ein Uhr 5 oder 18 Uhr 30",
    # other ranks
    "im 3. Stock, in der 2. Etage, die 7. Klasse": "im dritten Stock, in der zweiten Etage, die siebte Klasse",
    "Am Ende der 3. Woche ist der 2. Tag frei": "Am Ende der dritten Woche ist der zweite Tag frei",
    "Wir kommen am 3. Danach gehen wir.": "Wir kommen am dritten. Danach gehen wir.",
    # amounts
    "12,50 €, 12,00 €, 0,99 €, 1 € und 1.250,50 Euro": "12 Euro 50, 12 Euro, 99 Cent, ein Euro und 1.250 Euro 50",
    "3,5 kg, 1 h, 2 h, 50 km/h, 20 m², 20 °C": "3,5 Kilogramm, eine Stunde, 2 Stunden, 50 Kilometer pro Stunde, 20 Quadratmeter, 20 Grad",
    "3 x täglich 20x30 cm in 3–5 oder 7-9 Tagen": "3 mal täglich 20 mal 30 Zentimeter in 3 bis 5 oder 7 bis 9 Tagen",
    # short words
    "Ca. 5 Mio. Leute, z. B. Dr. Weiß, Hauptstr. 5, Nr. 7": "zirka 5 Millionen Leute, zum Beispiel Doktor Weiß, Hauptstraße 5, Nummer 7",
    "Brot, Käse usw. Dann Obst usw.": "Brot, Käse und so weiter. Dann Obst und so weiter.",
    "Heute -1 °C, Stand -1,50 €, nachts -5 Grad": "Heute minus ein Grad, Stand minus ein Euro 50, nachts minus 5 Grad",
    "Konzert am 12.03.2026 - 20:00 Uhr": "Konzert am zwölften März 2026 - 20 Uhr", "von 9 – 18 Uhr": "von 9 bis 18 Uhr",
    "am 5.12.25, 01.02.26": "am fünften Dezember 25, erster Februar 26",
    "vom 24.12. - 2.1. zu, am 31.12. und 1.1. auch": "vom vierund zwanzigsten Dezember bis zweiten Januar zu, am einund dreißigsten Dezember und am ersten Januar auch",
    "bis spätestens 15. März, am **14. Juni**, am 1., 2. und 3. Mai": "bis spätestens fünfzehnten März, am **vierzehnten Juni**, am ersten, zweiten und dritten Mai",
    "Ferien: 24.07. - 06.09.2027, vom 10.-12.5. zu, am 30.4./1.5. auf": "Ferien: vierund zwanzigster Juli bis sexten September 2027, vom zehnten bis zwölften Mai zu, am dreißigsten April und erster Mai auf",
    "auf 5. Mai verschoben, per 31. Dezember": "auf fünften Mai verschoben, per einund dreißigsten Dezember",
    # times
    "endet 18:30 Uhr, endet 18:30, RE 5 (14:05)": "endet 18 Uhr 30, endet 18 Uhr 30, RE 5 (14 Uhr 5)",
    "ab 13 h frei, Einlass 18 h, von 9 h bis 13 h": "ab 13 Uhr frei, Einlass 18 Uhr, von 9 Uhr bis 13 Uhr",
    "Mo 9:00-12:00, 18:30 - 20:00: Yoga": "Mo 9 Uhr bis 12 Uhr, 18 Uhr 30 bis 20 Uhr: Yoga",
    "8.30-12.00 Uhr, um 10.00, 12.00 und 14.00 Uhr": "8 Uhr 30 bis 12 Uhr, um 10 Uhr, 12 Uhr und 14 Uhr",
    "in 1:58,40 Minuten, 2:05 Stunden, 3:45 lang": "in einer Minute 58,40, 2 Stunden 5, 3 Minuten 45 lang",
    # results
    "schlägt Dänemark 24:23, mit 24:21 (12:10), ein 21:18-Sieg": "schlägt Dänemark 24 zu 23, mit 24 zu 21 (12 zu 10), ein 21 zu 18-Sieg",
    "1:10 mit Wasser verdünnen, Seitenverhältnis 16:10": "1 zu 10 mit Wasser verdünnen, Seitenverhältnis 16 zu 10",
    # more ranks
    "Im 1. und 2. Semester, die 5./6. Klasse, vom 3. bis 10. weg": "Im ersten und zweiten Semester, die fünfte und sexte Klasse, vom dritten bis zehnten weg",
    "zu deinem 50. Geburtstag, unsere 2. Mahnung, sein 3. Tor, zum 100. Mal": "zu deinem fünfzigsten Geburtstag, unsere zweite Mahnung, sein drittes Tor, zum hundertsten Mal",
    "Ein 2. Schreiben, ein 1. Ergebnis, ein 2. Baum. Kommt der 2. Bus?": "Ein zweites Schreiben, ein erstes Ergebnis, ein zweiter Baum. Kommt der zweite Bus?",
    "15 - 25 km/h, in 3 - 5 Tagen, 10.000-15.000 €, 0,5-1,0 mg, 49 €-89 €":
        "15 bis 25 Kilometer pro Stunde, in 3 bis 5 Tagen, 10.000 bis 15.000 Euro, 0,5 bis 1,0 Milligramm, 49 Euro bis 89 Euro",
    "Nach 1 Std. in 1 km, von 1 Mrd. Euro": "Nach einer Stunde in einem Kilometer, von einer Milliarde Euro",
    "Hr. Müller und Fr. Schmidt": "Herr Müller und Frau Schmidt",
    "§ 433 Abs. 1 S. 1 BGB, siehe S. 5": "§ 433 Absatz 1 Satz 1 BGB, siehe Seite 5",
    "Um 18 h, Beginn 18:30 h, Dauer 3 h": "Um 18 Uhr, Beginn 18 Uhr 30, Dauer 3 Stunden",
    "3-4 Eier, 100-200 €, 1914-1918 war Krieg": "3 bis 4 Eier, 100 bis 200 Euro, 1914 bis 1918 war Krieg",
    "35 Min. Danach 2 Std. Das gilt bis 15. Sept. Dann Mo–Fr. Am Samstag nicht.":
        "35 Minuten. Danach 2 Stunden. Das gilt bis fünfzehnten September. Dann Montag bis Freitag. Am Samstag nicht.",
    "Als der 1. Schnee fiel. Und der 2. Platz? Ein 2. Mal": "Als der erste Schnee fiel. Und der zweite Platz? Ein zweites Mal",
    "10 St. Schrauben, St. Pauli, Fr. 12.50 Uhr": "10 Stück Schrauben, Sankt Pauli, Freitag, 12 Uhr 50",
    "10 – 15 Minuten, 1990 – 2000, 20 – 30 €, 1,5 – 2 kg, 60-120 Minuten": "10 bis 15 Minuten, 1990 bis 2000, 20 bis 30 Euro, 1,5 bis 2 Kilogramm, 60 bis 120 Minuten",
    "Mehl (200 g), um 2 h verlängert, Zimmer 3 m breit": "Mehl (200 Gramm), um 2 Stunden verlängert, Zimmer 3 Meter breit",
    "Heute ist der 3. Ich wohne im 3.": "Heute ist der dritte. Ich wohne im dritten.", "1. Mai: Fest\n2. Juni: Ausflug": "erster Mai: Fest.\nzweiter Juni: Ausflug.",
    "1 Mio. Euro, 3 Mio. Euro": "eine Million Euro, 3 Millionen Euro",
    "Sie bzw. Ihr Partner, d. h. Sie, z. B.\nbei Dr.\nMeier": "Sie beziehungsweise Ihr Partner, das heißt Sie, zum Beispiel\nbei Doktor\nMeier",
    "Kiel gewinnt 31:28 (15:14), Maßstab 1:50, mit 15:12 Stimmen": "Kiel gewinnt 31 zu 28 (15 zu 14), Maßstab 1 zu 50, mit 15 zu 12 Stimmen",
    "Das Treffen ist am\n12. Mai. Er holt den\n3. Platz": "Das Treffen ist am\nzwölften Mai. Er holt den\ndritten Platz",
}
SAME = [
    "Er wurde 14. Dann ging er.", "1995 Euro", "Version 3.5.2 und 192.168.178.1", "Version 3.5.27", "16:9 im Bild", "So ist es. So, 3 Leute",
    # what looks like a date, a span, a unit or an abbreviation, but is something else
    "A 5 – 3 Verletzte", "10 – 4 = 6", "Im Jahr 2026 – 10 Jahre danach", "Python 3.11.12, v2.10.15, PHP 8.2.15", "Kapitel 3.2.10",
    "Rechnung 2025-118 liegt bei", "Boeing 737-800 der Ryanair", "Nummer 1234-5678 finden", "3-1 gewonnen", "§ 100g StPO, § 4h EStG", "Klasse 7g, Lindenweg 5g",
    "Aufgabe 3 g) lösen", "§ 3 m. w. N.", "Er hat eine 2.", "Drücken Sie die 1. Für alles andere die 2.", "3x = 12, 2x + 3 = 7", "Fr. 50.– im Monat",
    "der 5g, die Klassen 5g und 7h", "Lindenring 5g, 10115 Berlin", "offen bis 18 h", "Telefon 030–1234567", "Rechnung 2027–118", "Kapitel 1.2.-1.4. lesen", "3–1 gewonnen",
    "max.mustermann@example.de", "www.bergstr.de/angebote", "info@bahnhofstr.de, bergstr.de", "Schmidt u.a.m. und Registr.-Nr. 5",
    "Tel 030-12345 und 0151-23456", "Kapitel 1.2. Anfang", "Diese Art. Max. Heinrich VIII. kam", "A4-Blatt, COVID-19-Test, 10-jährige", "",
]


@pytest.mark.parametrize("text", GERMAN)
def test_german_as_a_person_reads_it(text):
    assert spoken(text, "de") == GERMAN[text]


@pytest.mark.parametrize("text", SAME)
def test_the_rest_stays(text):
    assert spoken(text, "de") == spoken(text, "fr") == text


def test_english_and_other_languages():
    assert spoken("- 6 blankets\n- at 6:05 or 6:00 pm", "en-us") == "6 blankets.\nat 6 oh 5 or 6 pm."
    assert spoken("Dr. Smith met Ms. Lee, No. 5, for $5.50 in 3-5 days. No. That is vs. St. Paul", "en-us") == (
        "Dr Smith met Miz Lee, number 5, for 5 dollars 50 in 3 to 5 days. No. That is versus St Paul")
    assert spoken("I paid $100, then $1, pages 10–20.\nHe lives on Main St. The street is approx.\n5 km", "en-us") == (
        "I paid 100 dollars, then 1 dollar, pages 10 to 20.\nHe lives on Main St. The street is approximately\n5 km")
    assert spoken("$5-10 or $50–$100, a $5 bill, US$500, 9:00 AM - 5:00 PM, at 8:00", "en-us") == (
        "5 to 10 dollars or 50 to 100 dollars, a 5 dollar bill, US$500, 9 AM to 5 PM, at 8 o'clock")
    for same in ("I said no. 10 minutes later", "Call 1–800–555–1234", "The phone number is 555–1234", "won 3–1"):
        assert spoken(same, "en-us") == same
    for text in ("$1.25 million, $5M, $10k and $3bn", "In 2026 – 10 years on", "Call 555-1234 or mail", "The Boeing 747-400 is old"):
        assert spoken(text, "en-us") == text
    assert spoken("- du 3. mai\n- 18:30", "fr") == "du 3. mai.\n18:30."


def test_no_text_takes_long():
    started = time.monotonic()
    for part in ("a", "1. ", "am ", "1", "- ", "\n", " ", "1.1.", "3-", "1,", "am 3. und ", "der 3. ", "12. / ", "Mo-", "am\n12. ", "1., ", "a@", "a-", "1:1 ", " *_"):
        for language in ("de", "en-us"):
            spoken(part * (4000 // len(part)), language)
    assert time.monotonic() - started < 10


def test_every_day_of_a_month_sounds_like_one():
    """eSpeak NG reads some written numbers in a strange way: "sechsten" as "sechs Teen"."""
    import espeakng_loader
    lib = phonemes.load(espeakng_loader.get_data_path().encode())
    try:
        lib.espeak_SetVoiceByName(b"de")
        said = [phonemes.sentences(lib, spoken(f"am {day}. Juni", "de"), {}) for day in range(1, 32)]
    finally:
        lib.espeak_Terminate()
    assert all(len(sentences) == 1 and sentences[0].endswith("tən jˈuːniː") for sentences in said), said
