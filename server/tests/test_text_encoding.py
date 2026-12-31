"""One rule for reading text files, wherever a person hands one over."""

import pytest

from studio_server import agent_files, ask, documents, skill_files, text_encoding

TEXT = "Größe: 5 €, „März“"


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16-le", "utf-16-be", "cp1252"])
def test_every_reader_reads_a_text_file_alike_and_it_can_be_written_back(encoding, monkeypatch):
    data = text_encoding.encode(TEXT, encoding)
    assert text_encoding.decode(data) == (TEXT, encoding)
    assert documents.extract("a.txt", data)["pages"][0]["text"] == TEXT
    assert skill_files._decode(data) == TEXT
    file = agent_files.decode(data, "a.txt")
    assert (file.text, file.encoding, file.encode(TEXT)) == (TEXT, encoding, data)

    class Pipe:
        buffer = type("Bytes", (), {"read": staticmethod(lambda: data)})
        isatty = staticmethod(lambda: False)

    monkeypatch.setattr(ask.sys, "stdin", Pipe)
    assert ask._piped() == TEXT


def test_what_no_encoding_fits():
    assert text_encoding.decode("ä".encode() + b"\xff") == ("Ã¤ÿ", text_encoding.GUESSED)
    assert text_encoding.decode(b"\x81") == ("\ufffd", text_encoding.GUESSED)
    # a mark of UTF-8 in front of something else: lines another program added
    assert text_encoding.decode(b"\xef\xbb\xbfGr\xfc\xdfe") == ("Grüße", text_encoding.GUESSED)
    with pytest.raises(ValueError):
        text_encoding.decode(b"\xff\xfeabc")
    with pytest.raises(UnicodeEncodeError):
        text_encoding.encode("→", text_encoding.GUESSED)
