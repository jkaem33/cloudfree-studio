"""One transfer per process. Input comes only from the supervisor's bundled catalog."""

import ctypes
import hashlib
import http.client
import json
import os
import ssl
import sys
import urllib.parse
from pathlib import Path


CERTIFICATES = "/etc/ssl/cert.pem"


def isolate():
    if sys.platform != "darwin":
        return isolate_elsewhere()
    # Install after loading the interpreter and before reading any job data.
    "localhost".encode("idna")
    lib = ctypes.CDLL("/usr/lib/libsandbox.dylib")
    error = ctypes.c_char_p()
    profile = b"""(version 1)
    (allow default)
    (deny process-exec process-fork file-read-data file-write* network-outbound network-bind)
    (allow file-read-data (subpath "/System") (subpath "/usr/lib") (subpath "/private/etc/ssl")
        (literal "/private/etc/hosts") (literal "/private/etc/resolv.conf"))
    (allow network-outbound (remote ip "*:443") (path "/private/var/run/mDNSResponder"))
    """
    if lib.sandbox_init(profile, 0, ctypes.byref(error)) != 0:
        raise PermissionError("Unable to isolate worker")


def isolate_elsewhere():
    """Windows and Linux: the backend next to this file does it. Raises if the minimum is out of reach."""
    global CERTIFICATES
    base = Path(__file__).resolve().parent
    packages = Path(sys.base_prefix) / ("Lib" if os.name == "nt" else "lib/python3.13") / "site-packages"
    sys.path += [str(base), str(packages)]  # -I and -S leave both out
    import importlib

    backend = importlib.import_module("modes_windows" if os.name == "nt" else "modes_linux")
    # Windows loads some of its root certificates only when one of its own programs asks, so there it is the file that
    # comes with Studio. None: the certificates of the system.
    CERTIFICATES = backend.ca_file()
    backend.isolate_worker()


class Refused(ValueError):
    """The answer is not the approved file. `code` is the exit code; without this class it was the connection."""

    def __init__(self, text, code):
        super().__init__(text)
        self.code = code


# Exit codes, read by `outcome` in studio_modes.py: HTTP errors 400 to 599 leave as 50 to 249.
CONTENT, ADDRESS, HTTP = 10, 11, 50


def validate(url, hosts):
    p = urllib.parse.urlsplit(url)
    if (
        p.scheme != "https"
        or p.username is not None
        or p.password is not None
        or p.port not in (443, None)
        or not p.hostname
        or not any((p.hostname.endswith(h) or p.hostname == h[1:]) if h.startswith(".") else p.hostname == h for h in hosts)
    ):
        raise Refused("Unapproved URL", ADDRESS)
    return p


def transfer(job, stream, connect=http.client.HTTPSConnection):
    """Write the file to `stream`, or its rest from `offset` on.

    A whole file is checked here before its last piece goes out. A rest can only be checked by size: Studio
    hashes the finished file again before it installs anything (`model_download.Fetcher.fetch`).
    """
    url, offset, size = job["url"], job.get("offset", 0), job["size"]
    if type(offset) is not int or not 0 <= offset < size:
        raise ValueError("Offset")
    for i in range(7):
        p = validate(url, job["hosts"] + (job["redirects"] if i else []))
        connection = connect(p.hostname, timeout=35, context=ssl.create_default_context(cafile=CERTIFICATES))
        try:
            path = urllib.parse.urlunsplit(("", "", p.path, p.query, ""))
            headers = {"Accept-Encoding": "identity", "User-Agent": "Cloudfree/3"}
            if offset:
                headers["Range"] = f"bytes={offset}-"
            connection.request("GET", path, headers=headers)
            response = connection.getresponse()
            if response.status in (301, 302, 303, 307, 308):
                url = urllib.parse.urljoin(url, response.getheader("Location"))
                continue
            partial = bool(offset) and response.status == 206
            if partial and response.getheader("Content-Range") != f"bytes {offset}-{size - 1}/{size}":
                raise Refused("Wrong range", CONTENT)
            if not partial and response.status != 200:
                code = response.status - 400 + HTTP if 400 <= response.status < 600 else CONTENT
                raise Refused("Transfer failed", code)
            digest = hashlib.sha256()
            position = offset if partial else 0
            while position < size:
                chunk = response.read(min(size - position, 256 * 1024))
                if not chunk:
                    raise ValueError("Short transfer")
                digest.update(chunk)
                position += len(chunk)
                if position == size and (response.read(1) or not partial and digest.hexdigest() != job["sha256"]):
                    raise Refused("Invalid content", CONTENT)
                # A server without ranges sends everything again: drop what is already on disk.
                stream.write(chunk[max(0, len(chunk) - (position - offset)):] if position > offset else b"")
            stream.flush()
            return
        finally:
            connection.close()
    raise Refused("Redirect limit", ADDRESS)


if __name__ == "__main__":
    isolate()
    try:
        transfer(json.load(sys.stdin), sys.stdout.buffer)
    except Refused as exc:
        sys.exit(exc.code)
