"""The phonemes of the Piper voices, with the real eSpeak NG and the real sherpa-onnx (no download, no voice).

SPOKEN holds what sherpa-onnx 1.13.8 with its own eSpeak NG gave a voice, written down before the change to version 2.
"""
import base64
import shutil
from pathlib import Path
from types import SimpleNamespace

import espeakng_loader
import pytest
import sherpa_onnx

from studio_server import audio_worker, phonemes
from studio_server.platform_support import IS_WINDOWS

SPOKEN = [
    ("de", "Guten Tag! Wie geht es dir, Anna? Gut; und dir: auch gut …",
     ["ɡˈuːtən tˈɑːk!", "viː ɡˈeːt ɛs dˈiːɾ, ˈanɑː?", "ɡˈuːt; ʊnt dˈiːɾ: ˌaʊx ɡˈuːt"]),
    ("de", "Am 3. Oktober kamen 1.250 Gäste – z. B. Dr. Weiß (aus Köln). „Schön!“, rief sie.",
     ["am dɾˈaɪ.", "ɔktˈoːbɜ kˌɑːmən ˈaɪn tˈaʊzənt tsvˈaɪhˈʊndɜt fˈʏnftsɪç ɡˈɛstə; tsˈɛt.", "bˈeː.", "dˌeːˈɛɾ.", "vˈaɪs ˌaʊs kˈœln.", "ʃˈøːn!", "rˈiːf ziː."]),
    ("de", "Erste Zeile\nzweite Zeile.\n\nNeuer Absatz\n\nEnde",
     ["ˈeːɾstə tsˈaɪlə tsvˈaɪtə tsˈaɪlə", "nˈɔøɜ ˈapzˌats", "ˈɛndə"]),
    ("de", "Ich möchte ein Brötchen. Das Meeting war gut",
     ["ɪç mˈœçtə aɪn bɾˈøːtçən.", "das mˈeːtɪŋ vɑːɾ ɡˈuːt"]),
    ("de", "Wirklich?! Ja... Nein!!! 3,5 €.\n- eins\n- zwei",
     ["vˈɪɾklɪç?", "jˈɑːnˈaɪn!", "dɾˈaɪ kɔmɑː fˈʏnf ˈɔøroː.", "aɪns tsvˈaɪ"]),
    # Longer than eSpeak NG reads at once: still one sentence, only without the space there
    ("de", " ".join(["Das ist ein langer Text ohne Punkt und Komma"]*20)+". Ende.",
     [" ".join(["das ɪst aɪn lˈaŋɜ tˈɛkst ˈoːnə pˈʊŋkt ʊnt kˈɔmɑː"]*16
               + ["das ɪstaɪn lˈaŋɜ tˈɛkst ˈoːnə pˈʊŋkt ʊnt kˈɔmɑː"]
               + ["das ɪst aɪn lˈaŋɜ tˈɛkst ˈoːnə pˈʊŋkt ʊnt kˈɔmɑː"]*3)+".", "ˈɛndə."]),
    ("en-us", "Hello world. How are you, Anna? Fine; and you: also fine...",
     ["həlˈoʊ wˈɜːld.", "hˈaʊ ɑːɹ juː, ˈænə?", "fˈaɪn; ænd juː: ˈɔːlsoʊ fˈaɪn"]),
    ("en-us", "\"Really?\" she asked - at 3:45 p.m. on No. 5, e.g. today (yes). OK!",
     ["ɹˈiəli?", "ʃiː ˈæskt æt θɹˈiː fˈɔːɹɾi fˈaɪv pˌiːˈɛm ˌɔn nˈoʊ.", "fˈaɪv, fˌɔːɹɛɡzˈæmpəl tədˈeɪ jˈɛs.", "ˌoʊkˈeɪ!"]),
    ("en-us", "It's 2.5 – or 3—maybe.\n\nNew paragraph",
     ["ɪts tˈuː pɔɪnt fˈaɪv; ɔːɹ θɹˈiː mˈeɪbiː", "nˈuː pˈæɹəɡɹˌæf"]),
    ("fr", "Quelle surprise ! Ça va ? Oui ; peut-être… « Bien », dit-il.",
     ["kɛl syʁpʁˈiz!", "sa vˈa?", "wˈi; pˈøtˈɛtʁbjˈɛ̃, dˈitˈil."]),
    ("es", "¿Cómo estás? ¡Muy bien! Bueno, ¿y tú?",
     ["kˈomo estˈas?", "mˈuj βjˈen!", "bwˈeno, i tˈu?"]),
    ("it", "Come stai? Bene, grazie; e tu? Perché no…",
     ["kˌome stˈaj?", "bˈɛne, ɡrˈatsje; e tˈu?", "perkˌe nˈɔ"]),
    ("nl", "Hoe gaat het? Goed, dank je: en ’s avonds?",
     ["hˈu ɣˈaːt hət?", "ɣˈut, dˈɑŋk jə: ɛn s ˈaːvɔnts?"]),
    ("pt-br", "Como vai você? Tudo bem, a ação e o coração.",
     ["kˌomʊ vaɪ vosˈe?", "tˈudʊ bˈeɪŋ, a asˈɐ̃ʊ̃ i ʊ kˌoɾasˈɐ̃ʊ̃."]),
]
# A model with the inputs of a Piper voice that gives back the numbers of its phonemes, divided by 1000, as sound
MODEL = base64.b64decode(
    "CAg6kwIKGwoFaW5wdXQSAWYiBENhc3QqCQoCdG8YAaABAgomEgFrIghDb25zdGFudCoXCgV2YWx1ZSoLEAEiBAAAekRCAWugAQQKDgoBZgoBax"
    "IBZCIDRGl2CjASAXMiCENvbnN0YW50KiEKBXZhbHVlKhUIAxAHOgwBAf///////////wFCAXOgAQQKFwoBZAoBcxIGb3V0cHV0IgdSZXNoYXBl"
    "EgNpZHNaGQoFaW5wdXQSEAoOCAcSCgoDEgFOCgMSAUxaHAoNaW5wdXRfbGVuZ3RocxILCgkIBxIFCgMSAU5aFAoGc2NhbGVzEgoKCAgBEgQKAg"
    "gDYh0KBm91dHB1dBITChEIARINCgIIAQoCCAEKAxIBTUIECgAQDQ==")
SYMBOLS = sorted({char for _, _, sentences in SPOKEN for char in "".join(sentences)} | set("cç\u0327"))
TOKENS = {char: number for number, char in enumerate(["_", "^", "$", *SYMBOLS])}


def voice(folder, language, tokens=TOKENS):
    """The folder of a voice as in its archive, with only the data its language needs."""
    source = Path(espeakng_loader.get_data_path())
    data = folder/"espeak-ng-data"
    shutil.copytree(source/"lang", data/"lang")
    for name in ("phontab", "phonindex", "phondata", "intonations", f"{language[:2]}_dict", "en_dict"):
        shutil.copy(source/name, data/name)
    (folder/"tokens.txt").write_text("".join(f"{char} {number}\n" for char, number in tokens.items()), encoding="utf-8")
    about = {"model_type": "vits", "comment": "piper", "language": "x", "voice": language, "has_espeak": "1",
             "n_speakers": "1", "sample_rate": "22050"}
    entries = [b"\x0a%c%s\x12%c%s" % (len(key), key.encode(), len(value), value.encode()) for key, value in about.items()]
    (folder/"voice.onnx").write_bytes(MODEL + b"".join(b"\x72%c%s" % (len(entry), entry) for entry in entries))
    return folder


@pytest.fixture(scope="module")
def voices(tmp_path_factory):
    # A name eSpeak NG could not open on Windows, and a path it would cut off elsewhere
    root = tmp_path_factory.mktemp("Jörg Müller") / ("x" if IS_WINDOWS else "x"*200)
    return {language: voice(root/language, language) for language in {language for language, _, _ in SPOKEN}}


@pytest.mark.parametrize("language,text,sentences", SPOKEN)
def test_the_phonemes_are_those_of_sherpa_onnx_1(voices, language, text, sentences):
    assert phonemes.phonemize(text, language, voices[language]) == sentences


@pytest.mark.parametrize("language,text,sentences", SPOKEN)
def test_every_phoneme_reaches_the_model(voices, language, text, sentences):
    """The whole way through sherpa-onnx: start, then every phoneme with a gap after it, then the end."""
    folder = voices[language]
    samples = audio_worker.Voice(sherpa_onnx, folder, folder/"voice.onnx").generate(text, speed=1).samples
    expected = [number for sentence in sentences for number in (1, *(TOKENS[char] for char in sentence), 2)]
    assert [round(value*1000) for value in samples if value] == expected


def test_a_voice_gets_only_phonemes_it_knows(tmp_path):
    """Kerstin knows "ç" by name only and was trained with "c" for it; sherpa-onnx 2 would give her the "ç"."""
    tokens = {char: number for char, number in TOKENS.items() if char != "\u0327"}
    folder = voice(tmp_path/"voice", "de", tokens)
    assert phonemes.phonemize("ich", "de", folder) == ["ɪc"]
    samples = audio_worker.Voice(sherpa_onnx, folder, folder/"voice.onnx").generate("ich", speed=1).samples
    assert [round(value*1000) for value in samples if value] == [1, tokens["ɪ"], tokens["c"], 2]


@pytest.mark.parametrize("text,last,end", [
    ("Hallo. W", False, (".", True)), ("Hallo.", True, (".", True)), ("Hallo", True, ("", True)),
    ("eins, z", False, (", ", False)), ("so: a", False, (": ", False)), ("so; a", False, ("; ", False)),
    ("so – a", False, ("; ", False)), ("Na?! J", False, ("?", True)), ("Na!? J", False, ("!", True)),
    ("Ja... N", False, ("", False)), ("Ja… N", False, ("", False)), ("Ja.. N", False, (".", True)),
    ("Ende.\n\nN", False, ("", True)), ("Titel\n\nN", False, ("", True)), ("a:\n- b", False, ("", False)),
    ("Ja.)", False, (".", True)), ("- .", True, ("", True)), ("sehr lang z. b", False, ("", False)),
    ("sehr lang 3.5", False, ("", False)), ("好。再", False, ("", True)), ("مرحبا؟ ك", False, ("?", True)),
])
def test_the_end_of_a_clause(text, last, end):
    assert phonemes.clause_end(text, last) == end


def test_a_voice_without_its_data_is_an_error(tmp_path, voices):
    (tmp_path/"tokens.txt").write_text("a 1\n")
    with pytest.raises(ValueError):
        phonemes.phonemize("a", "de", tmp_path)
    with pytest.raises(ValueError):
        phonemes.phonemize("a", "no-such-language", voices["de"])


def test_a_voice_sherpa_onnx_refuses_is_an_error(tmp_path):
    config = SimpleNamespace(validate=lambda: False)
    fake = SimpleNamespace(OfflineTtsVitsModelConfig=lambda **_: None, OfflineTtsModelConfig=lambda **_: None,
                           OfflineTtsConfig=lambda **_: config)
    with pytest.raises(ValueError):
        audio_worker.Voice(fake, tmp_path, tmp_path/"a.onnx")
