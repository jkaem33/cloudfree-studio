# Security

## Model

Cloudfree Studio is built for **one person at one Mac**. There is deliberately no login; protection comes from nothing being reachable from outside:

- The server listens only on `127.0.0.1` and `::1`. Any other address aborts the start (`STUDIO_HOST`).
- Requests with a foreign `Host` header are rejected with 421, requests from other websites (Origin/`Sec-Fetch-Site`) with 403, so no web page in your browser can remote-control Studio.
- There are no network connections at runtime: Hugging Face and Transformers offline mode are enforced, the image engine runs with `--offline --no-download-missing`, and a self-test reports unexpected connections.
- The image engine is verified by sha256, the model files through a manifest.
- Files from chats, documents and knowledge folders are treated as untrusted: text from them cannot start image jobs, only proposals the person confirms.

Out of scope: other users or malware on the same Mac. Anyone who can run code locally can also use Studio.

## Reporting a vulnerability

Please **do not open a public issue**. Use GitHub's private reporting instead: *Security → Report a vulnerability* in this repository. Describe what happens, how to reproduce it and which version (`git rev-parse --short HEAD`) is affected. You will get an answer within 14 days.
