"""The empty page in which the interface shows an HTML page the model wrote, with its scripts (`HtmlRun.tsx`).

A document in `srcdoc` or from a blob takes over the content security policy of Studio, and that rightly allows no
script inside a page. So the frame loads this address, which has a policy of its own: scripts and styles written in
the page run, and nothing else. No request goes out, also not to Studio, no form is sent, and no address can be framed.
`sandbox` stands here and at the frame: without "allow-same-origin" the page belongs to no origin, so it reaches
neither the storage nor the interface of Studio, and without "allow-popups" and "allow-top-navigation" it opens
nothing. Where the frame itself may go is limited by the policy of Studio around it (`security.py`).

The only thing the page knows is to take one text from the window around it and to become that text.
Blocked in Enterprise (`enterprise.blocked`): there no code of a model runs.
"""

from fastapi import FastAPI
from fastapi.responses import HTMLResponse

PATH = "/api/preview/page"
SANDBOX = "allow-scripts allow-forms"  # without forms a page would not even hear that a button in one was pressed
POLICY = "; ".join([
    f"sandbox {SANDBOX}",
    "default-src 'none'",
    "script-src 'unsafe-inline'",
    "style-src 'unsafe-inline'",
    "img-src data: blob:",
    "font-src data: blob:",
    "media-src data: blob:",
    "form-action 'none'",
    "base-uri 'none'",
    "frame-ancestors 'self'",
])
HEADERS = {
    "Content-Security-Policy": POLICY,
    # Nothing but this address again (a page may start itself anew), and that also holds for what the policy has no word
    # for: WebRTC, preconnect, prerender. Only a new Chromium knows it. For the others the script that `htmlRun.ts` puts
    # in front of every page does what a page can do for itself
    "Connection-Allowlist": "(response-origin)",
    "X-Frame-Options": "SAMEORIGIN",
    "Permissions-Policy": "camera=(), geolocation=(), payment=(), usb=(), microphone=(), display-capture=(), clipboard-read=(), midi=()",
    "Cache-Control": "no-store",
}
PAGE = """<!doctype html><meta charset="utf-8"><title>Preview</title><script>
addEventListener('message', function take(event) {
  if (event.source !== parent || typeof event.data !== 'string') return
  removeEventListener('message', take)
  document.open()
  document.write(event.data)
  document.close()
})
parent.postMessage({ preview: 'ready' }, '*')
</script>
"""


def register(app: FastAPI) -> None:
    @app.get(PATH, response_class=HTMLResponse, include_in_schema=False)
    async def preview_page():
        return HTMLResponse(PAGE, headers=HEADERS)
