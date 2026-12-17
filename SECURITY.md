# Security

## Model

Cloudfree Studio is built for **one person at one computer**. There is deliberately no login; protection comes from nothing being reachable from outside:

- The server listens only on `127.0.0.1` and `::1`. Any other address aborts the start (`STUDIO_HOST`).
- Requests with a foreign `Host` header are rejected with 421, requests from other websites (Origin/`Sec-Fetch-Site`) with 403, so no web page in your browser can remote-control Studio.
- There are no network connections at runtime, except model downloads the person starts in the model manager (or `setup.sh`): those fetch only the files listed in the catalog (`server/src/studio_server/catalog.json`, pinned URLs, sizes and sha256) over HTTPS from the catalog hosts and their CDNs, and never start on their own. Otherwise Hugging Face and Transformers offline mode are enforced, the image engine runs with `--offline --no-download-missing`, llama.cpp runs with `--offline`, and a self-test reports unexpected connections.
- The image engine is verified by sha256, the model files through a manifest. Every downloaded file is checked against the catalog's sha256 before it is used; archives are unpacked only if no member points outside their folder.
- The llama.cpp chat backend runs `llama-server` as a child process bound to `127.0.0.1` on a free port, with a random API key passed in the environment, a filtered environment and `--offline`. Studio never uses a foreign server on that port. If Studio itself is killed hard, the child keeps running (and holding memory) until the next start of Studio stops it via its PID file; it stays bound to `127.0.0.1` and needs the random key, so nothing else can use it in the meantime.
- Hardware detection (for model recommendations) reads only local system information (chip, memory, graphics card, free space), never serial numbers, and sends nothing anywhere.
- Files from chats, documents and knowledge folders are treated as untrusted: text from them cannot start image jobs, only proposals the person confirms.

Out of scope: other users or malware on the same Mac. Anyone who can run code locally can also use Studio.

## Reporting a vulnerability

Please **do not open a public issue**. Use GitHub's private reporting instead: *Security → Report a vulnerability* in this repository. Describe what happens, how to reproduce it and which version (`git rev-parse --short HEAD`) is affected. You will get an answer within 14 days.
