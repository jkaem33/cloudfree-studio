"""Text to phonemes for the Piper voices, with eSpeak NG.

sherpa-onnx 1 contained eSpeak NG with an added function that also told how a clause ends. Since version 2 the caller
brings the phonemes. eSpeak NG now comes from the package `espeakng-loader`, without that function, so the end of each
clause is read from the text here. The rules are those of `ReadClause` in eSpeak NG and `phonemize_eSpeak` in
piper-phonemize: the voices were trained with exactly these phonemes, and test_phonemes.py compares both.
"""
import contextlib
import ctypes
import re
import unicodedata

# What a voice reads at the end of a clause -> the characters eSpeak NG ends it at, in every script it knows
MARKS = {
    ".": ".\u06d4\u0701\u0704\u1362\u166e\u1803\u1809\u2cf9\u2cfe\u2e33\u2e3c\ua4ff\ua60e\ua6f3\ufe12\ufe52\uff61",
    "?": "?\u037e\u061f\u0709\u1367\u1945\u2047\u2753\u2754\u2cfa\u2cfb\ua60f\ua6f7\ufe16\ufe56",
    "!": "!\u0703\u07f9\u1944\u203c\u2755\u2757\u2762\u2763\ufe15\ufe57",
    ", ": ",\u055d\u060c\u0702\u07f8\u0f14\u1363\u1802\u1808\u2e32\u2e34\u2e41\ua4fe\ua60d\ua6f5\ufe10\ufe11\ufe50\ufe51\uff64",
    ": ": ":\u0706\u0707\u1365\u1366\u1804\u2982\ua6f4\ufe13\ufe55",
    "; ": ";\u0387\u061b\u0708\u1364\u2013\u2014\u204f\u2e35\u2e3a\u2e3b\ua6f6\ufe14\ufe31\ufe32\ufe54",
}
MARK = {char: mark for mark, chars in MARKS.items() for char in chars}
# These end a sentence or only a clause without a mark, also with no space after them
SILENT_SENTENCE = "\u0589\u0700\u0964\u0965\u0df4\u0f0d\u0f0e\u10fb\u1368\u2029\u3002\uff01\uff0e\uff1f"
SILENT_CLAUSE = "\u2026\u00a1\u00bf\u3001\uff0c\uff1a\uff1b"
# Of several in a row the first one counts, and three dots are an ellipsis
_ANY = f"[{re.escape(''.join(MARK) + SILENT_SENTENCE + SILENT_CLAUSE)}]"
END = re.compile(rf"(?<!{_ANY})(\.{{3,}}|{_ANY}){_ANY}*\Z")
BRACKETS = "()[]{}<>\"'`\u00ab\u00bb\u300a\u300b\u2014\u2015\u2016\u2017\u2018\u2019\u201a\u201b\u201c\u201d\u201e\u201f"
MAPPED = {"pt-br": {"c": "k"}}  # as in piper-phonemize


def clause_end(text, last):
    """(mark, whether a sentence ends) for the part of the text eSpeak NG has just read.

    Except at the end of the text (`last`), that part also holds the first character of the next clause.
    """
    clause, following = (text, "") if last else (text[:-1], text[-1:])
    body = clause.rstrip()
    space = clause[len(body):]
    if space.count("\n") > 1 or "\u2029" in space:
        return "", True
    # In a line, a mark with no letter or digit before it does not end a clause
    if (found := END.search(body)) and ("\n" in space or any(map(str.isalnum, body))):
        char = found[1]
        if char in SILENT_SENTENCE:
            return "", True
        if char == "." and following.islower() and "\n" not in space:
            return "", False  # an abbreviation; the clause ends because it is long
        if char in MARK and (last or space or following in BRACKETS+"?"):
            return MARK[char], char in MARKS["."]+MARKS["?"]+MARKS["!"]
    return "", last


def load(data):
    """eSpeak NG with the data folder of a voice."""
    import espeakng_loader
    lib = ctypes.CDLL(espeakng_loader.get_library_path())
    lib.espeak_Initialize.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_char_p, ctypes.c_int]
    lib.espeak_SetVoiceByName.argtypes = [ctypes.c_char_p]
    lib.espeak_TextToPhonemes.argtypes = [ctypes.POINTER(ctypes.c_void_p), ctypes.c_int, ctypes.c_int]
    lib.espeak_TextToPhonemes.restype = ctypes.c_char_p
    # 2: no sound output. 0x8000: return an error instead of ending the process
    if lib.espeak_Initialize(2, 0, data, 0x8000) <= 0:
        raise ValueError("eSpeak NG data")
    return lib


def phonemize(text, language, root):
    """The phonemes of each sentence. `root`: folder of the voice, with tokens.txt and espeak-ng-data."""
    # Only what the voice knows: Kerstin learned "ich" without the cedilla of the "ç". sherpa-onnx 2 would put the "ç"
    # together again, and that is in her list but was never trained.
    known = {line[:1] for line in (root/"tokens.txt").read_text(encoding="utf-8").split("\n")}
    # From inside the folder: eSpeak NG cuts long paths off, and on Windows it cannot open every user name
    with contextlib.chdir(root):
        lib = load(b"espeak-ng-data")
        try:
            if lib.espeak_SetVoiceByName(language.encode()):
                raise ValueError("eSpeak NG language")
            found = sentences(lib, text, MAPPED.get(language, {}))
        finally:
            lib.espeak_Terminate()
    return ["".join(char for char in sentence if char in known) for sentence in found]


def sentences(lib, text, mapped):
    data = text.encode()
    buf = ctypes.create_string_buffer(data)
    start = ctypes.addressof(buf)
    pointer = ctypes.c_void_p(start)
    result, sentence, pos = [], None, 0
    while pointer.value is not None:
        # 1: the text is UTF-8. 2: phonemes in the International Phonetic Alphabet
        spoken = lib.espeak_TextToPhonemes(ctypes.byref(pointer), 1, 2)
        last = pointer.value is None
        end = len(data) if last else pointer.value-start
        part = data[pos:end].decode(errors="replace")
        mark, stop = clause_end(part, last)
        pos = end if last else end-len(part[-1:].encode())
        # "(en)" and "(de)" around words of another language are not spoken
        spoken = re.sub(r"\([^)]*(\)|\Z)", "", unicodedata.normalize("NFD", (spoken or b"").decode()))
        sentence = (sentence or "") + "".join(mapped.get(char, char) for char in spoken) + mark
        if stop:
            result.append(sentence)
            sentence = None
    if sentence:
        result.append(sentence)
    return result
