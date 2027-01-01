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
}
SAME = [
    "Er wurde 14. Dann ging er.", "1995 Euro", "Version 3.5.2 und 192.168.178.1", "Version 3.5.27", "16:9 und 2:05 Stunden", "-5 Grad", "So ist es. So, 3 Leute",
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
    assert spoken("- du 3. mai\n- 18:30", "fr") == "du 3. mai.\n18:30."


def test_no_text_takes_long():
    started = time.monotonic()
    for part in ("a", "1. ", "am ", "1", "- ", "\n", " ", "1.1.", "3-", "1,", "am 3. und ", "der 3. ", "12. / ", "Mo-"):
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
