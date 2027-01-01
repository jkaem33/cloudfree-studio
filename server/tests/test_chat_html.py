"""Chat export as one self-contained offline HTML file (chat_html.py, GET /api/chats/{id}/export.html)."""

from __future__ import annotations

import base64
import io
import json
import re
from datetime import datetime
from html.parser import HTMLParser
from urllib.parse import unquote

from PIL import Image

from studio_server.chat_html import CSP, chat_html, file_names

from conftest import read_sse


def png_bytes(size=(64, 48), color=(200, 30, 30)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return buf.getvalue()


class _Collect(HTMLParser):
    """Every tag with its attributes (to check for scripts and remote resources)."""

    def __init__(self):
        super().__init__()
        self.tags: list[tuple[str, dict]] = []

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))


def tags(html: str) -> list[tuple[str, dict]]:
    p = _Collect()
    p.feed(html)
    return p.tags


def assert_self_contained(html: str) -> None:
    found = tags(html)
    names = {t for t, _ in found}
    assert "script" not in names and "iframe" not in names and "object" not in names and "link" not in names
    for tag, attrs in found:
        for key, value in attrs.items():
            assert not key.startswith("on"), (tag, key)
            if key in ("src", "srcset", "poster", "background"):
                assert value.startswith("data:"), (tag, key, value[:40])
        if tag == "a":
            assert attrs["href"].startswith(("http://", "https://", "mailto:")) and attrs["rel"] == "noopener noreferrer"
    assert "@import" not in html and "url(" not in html


CHAT = {
    "id": "c1",
    "title": "Plan <for> “Q1”",
    "created_at": "2026-12-01T09:30:00+00:00",
    "summary": "Earlier we spoke about **X**.",
    "summary_of": {"id": "c0", "title": "Old chat"},
    "messages": [
        {"id": "m1", "role": "user", "content": "Explain $a^2+b^2=c^2$ and <script>alert(1)</script>",
         "created_at": "2026-12-01T09:31:00+00:00",
         "documents": [{"name": "lease.pdf", "kind": "pdf", "pages_total": 3}],
         "images": [{"id": "img1", "name": "photo.jpg"}, {"id": "gone", "name": "lost.jpg"}],
         "wissen": [{"n": 1, "rel": "Docs/a.md", "name": "a.md"}]},
        {"id": "m2", "role": "assistant", "content": "# Answer\n\n```py\nx = 1 < 2\n```\n\n[docs](https://example.org)\n\nIt says so [W1].",
         "thinking": "SECRET THOUGHTS", "created_at": "2026-12-01T09:32:00+00:00",
         "stats": {"finish_reason": "length", "tokens": 5, "model": "Qwen3.6 35B-A3B"},
         "auftraege": [{"job_id": "j1", "sheet": "B-0001", "prompt": "a red square", "image_id": "g1", "state": "fertig"},
                       {"job_id": "j2", "sheet": "B-0002", "prompt": "never made", "image_id": None}]},
        {"id": "m3", "role": "user", "content": "stop", "created_at": "2026-12-01T09:33:00+00:00"},
        {"id": "m4", "role": "assistant", "content": "partial", "interrupted": True},
        {"id": "m5", "role": "assistant", "content": "still writing", "partial": True},
        {"id": "m6", "role": "system", "content": "hidden"},
    ],
}


def loaders(calls):
    jpeg = io.BytesIO()
    Image.new("RGB", (8, 8)).save(jpeg, "JPEG")

    def chat_image(image_id):
        calls.append(("chat", image_id))
        return (jpeg.getvalue(), "image/jpeg") if image_id == "img1" else None

    def gallery(image_id):
        calls.append(("gallery", image_id))
        return (png_bytes(), "image/png") if image_id == "g1" else None

    return chat_image, gallery


def test_document_is_complete_and_self_contained():
    calls: list = []
    chat_image, gallery = loaders(calls)
    html = chat_html(CHAT, lang="en", version="2.1.0", persona="Coder",
                     chat_image=chat_image, gallery_image=gallery, now=datetime(2026, 12, 18, 12, 0))
    assert html.startswith("<!doctype html>\n<html lang=\"en\">")
    assert f'<meta http-equiv="Content-Security-Policy" content="{CSP}">' in html
    assert '<meta name="color-scheme" content="light dark">' in html and "prefers-color-scheme:dark" in html
    paper = html[html.index("@media print"):html.index("</style>")]
    assert "tr,figure" in paper and "article{break-inside" not in paper  # a long answer goes on on the next page
    assert '<meta name="referrer" content="no-referrer">' in html
    assert_self_contained(html)
    # header: title (escaped), model, persona, dates, version
    assert "<title>Plan &lt;for&gt; “Q1”</title>" in html and "<h1>Plan &lt;for&gt; “Q1”</h1>" in html
    assert "Model: Qwen3.6 35B-A3B" in html and "Persona: Coder" in html
    assert "Exported <time" in html and "Dec 18, 2026, 12:00 PM" in html and "Created <time" in html
    assert "Cloudfree Studio 2.1.0" in html
    # content: summary, markdown, math, code, links, notes
    assert "Continues “Old chat”. Summary:" in html and "<strong>X</strong>" in html
    assert "<math" in html and "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert '<h3>Answer</h3>' in html and '<code class="language-py">x = 1 &lt; 2</code>' in html
    assert '<a href="https://example.org" rel="noopener noreferrer">docs</a>' in html
    assert "Attached: lease.pdf (3 pages)" in html and "Sources: [1] Docs/a.md" in html and "It says so [1]." in html
    assert "(Answer cut short)" in html and "(Stopped)" in html
    # never: thinking, partial answers, system messages
    assert "SECRET THOUGHTS" not in html and "still writing" not in html and "hidden" not in html
    # images: chat image and gallery preview embedded, missing ones named
    imgs = [a for t, a in tags(html) if t == "img"]
    assert [a["src"].split(";")[0] for a in imgs] == ["data:image/jpeg", "data:image/png"]
    assert imgs[1]["alt"] == "Image ordered: a red square"
    assert "Image “lost.jpg” (no longer available)" in html and "Image ordered: never made" in html
    assert ("gallery", "g1") in calls and ("gallery", None) not in calls
    assert html.count("<article") == 4


def test_each_answer_names_the_model_that_wrote_it():
    chat = {"title": "x", "messages": [
        {"role": "assistant", "content": "a", "stats": {"model": "Gemma 3 12B"}},
        {"role": "assistant", "content": "b"},
    ]}
    html = chat_html(chat, lang="en")
    assert "<span>Gemma 3 12B</span>" in html and "<span>Answer</span>" in html
    assert "Model: Gemma 3 12B<" in html


def test_an_old_chat_is_not_credited_to_the_model_that_is_active_now(client):
    """Chats up to 2.2 do not say which model answered."""
    studio = client.app.state.studio
    chat = client.post("/api/chats").json()
    path = studio.chats.dir / f"{chat['id']}.json"
    saved = json.loads(path.read_text())
    saved["messages"] = [{"id": "a" * 16, "role": "user", "content": "Hi"},
                         {"id": "b" * 16, "role": "assistant", "content": "Hello"}]
    path.write_text(json.dumps(saved))
    html = client.get(f"/api/chats/{chat['id']}/export.html?lang=en").text
    active = studio.llm_view()["model"]
    assert active and active not in html and "<span>Answer</span>" in html


def test_german_labels_and_image_budget():
    calls: list = []
    chat_image, gallery = loaders(calls)
    html = chat_html(CHAT, lang="de", version="2.1.0", chat_image=chat_image, gallery_image=gallery,
                     image_budget=100)
    assert '<html lang="de">' in html and ">Du<" in html and "Modell: Qwen" in html
    assert "(Antwort gekürzt)" in html and "(Abgebrochen)" in html and re.search(r"Exportiert am <time[^>]*>\d\d\.\d\d\.\d{4}, \d\d:\d\d</time>", html)
    assert "Bild „photo.jpg“ nicht eingebettet" in html
    assert "<img" not in html


def test_loader_errors_never_break_the_export():
    def broken(_id):
        raise OSError("disk gone")

    html = chat_html(CHAT, lang="en", chat_image=broken, gallery_image=broken)
    assert "Image “photo.jpg” (no longer available)" in html and "<img" not in html


def test_file_names_are_cleaned():
    ascii_name, utf8 = file_names('Plan: "Q1" / Ärger?', datetime(2026, 12, 18))
    assert ascii_name == "chat-2026-12-18.html" and utf8 == "Plan Q1 Ärger 2026-12-18.html"
    assert file_names("   ", datetime(2026, 1, 2))[1] == "Chat 2026-01-02.html"
    assert file_names("Als Sicherheit zahlt der Mieter…", datetime(2026, 1, 2))[1] == "Als Sicherheit zahlt der Mieter 2026-01-02.html"
    assert file_names("Wort " * 30, datetime(2026, 1, 2))[1] == "Wort " * 16 + "2026-01-02.html"


def test_export_route(client, settings, fake_llm):
    chat = client.post("/api/chats", json={"title": "Mein Plan"}).json()
    with client.stream("POST", f"/api/chats/{chat['id']}/messages", json={"content": "Hallo **du**"}) as r:
        read_sse(r)
    # an image ordered from the chat, rendered into the gallery
    studio = client.app.state.studio
    meta = studio.images.save(png_bytes((640, 480)), {"prompt": "Leuchtturm", "preset": "entwurf"}, "B-0001")
    path = settings.chats_dir / f"{chat['id']}.json"
    data = json.loads(path.read_text())
    data["messages"][-1]["auftraege"] = [{"job_id": "j", "sheet": "B-0001", "prompt": "Leuchtturm",
                                          "image_id": meta["id"], "state": "fertig"}]
    path.write_text(json.dumps(data))

    r = client.get(f"/api/chats/{chat['id']}/export.html?lang=en")
    assert r.status_code == 200
    assert r.headers["content-type"] == "text/html; charset=utf-8"
    assert r.headers["cache-control"] == "no-store"
    disposition = r.headers["content-disposition"]
    assert disposition.startswith('attachment; filename="chat-') and disposition.endswith(".html")
    utf8 = unquote(re.search(r"filename\*=UTF-8''(.+)$", disposition).group(1))
    assert utf8.startswith("Mein Plan ") and utf8.endswith(".html")
    html = r.text
    assert_self_contained(html)
    assert "<strong>du</strong>" in html and "Hallo Welt!" in html and ">You<" in html
    src = [a["src"] for t, a in tags(html) if t == "img"][0]
    # the gallery preview (WebP, max 512 px), not the full image
    assert src.startswith("data:image/webp;base64,")
    preview = Image.open(io.BytesIO(base64.b64decode(src.split(",", 1)[1])))
    assert max(preview.size) <= 512

    # language from the request when no ?lang
    r = client.get(f"/api/chats/{chat['id']}/export.html", headers={"X-Cloudfree-Lang": "de"})
    assert ">Du<" in r.text and '<html lang="de">' in r.text
    assert client.get(f"/api/chats/{chat['id']}/export.html?lang=fr").status_code == 422
    assert client.get("/api/chats/nope/export.html").status_code == 404


def test_export_route_follows_the_same_origin_rules(client):
    chat = client.post("/api/chats").json()
    r = client.get(f"/api/chats/{chat['id']}/export.html", headers={"Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 403


def test_a_question_with_buttons_is_a_list_but_not_in_the_persons_own_words():
    block = '```json\n{"question": "Tea?", "options": ["Yes", "No"]}\n```'
    out = chat_html({"title": "T", "messages": [{"role": "user", "content": block}, {"role": "assistant", "content": block}]}, lang="en")
    own, answer = out.split('<article class="model">')
    assert "<pre>" in own and "<li>" not in own and "<li>Yes</li>" in answer and "<pre>" not in answer


def test_the_tables_of_a_chat_share_one_limit():
    wide = "a|" * 1_000 + "\n" + "-|" * 1_000 + "\n" + "|\n" * 99
    out = chat_html({"title": "T", "messages": [{"role": "assistant", "content": wide}] * 10}, lang="en")
    assert out.count("<table>") == 2 and out.count("<pre><code>a|a|") == 8
