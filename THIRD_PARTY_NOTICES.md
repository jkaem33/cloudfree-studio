# Third-party notices

What Cloudfree Studio ships, builds or downloads from other projects, and under which licenses. Studio itself is licensed under the [Apache License 2.0](LICENSE) (see also [NOTICE](NOTICE)). For the models and engines, [docs/LICENSES.md](docs/LICENSES.md) has the full table; this file explains what is **bundled** (redistributed by this project) and what is only **downloaded** on your computer. As of 18 Dec 2026; the linked originals and the license files inside each package are authoritative.

## Summary

| What | How it reaches your computer | Redistributed by this project? |
|---|---|---|
| Studio's own code, icons and logo | the repository, the release files | yes (Apache-2.0; logo see below) |
| Rust crates of the desktop app | compiled into the Windows and Linux installers | **yes**, see [Desktop app](#desktop-app-windows-and-linux-installers) |
| npm packages of the interface | `npm ci` downloads them; `npm run build` bundles them into `server/static` on your computer | no: you build the bundle yourself; their notices are in `web/node_modules/*/LICENSE*` |
| Python packages of the server | `uv sync` downloads them from PyPI into `server/.venv` | no |
| Engines and models (llama.cpp, stable-diffusion.cpp, the Draw Things engine, Real-ESRGAN, Qwen, Whisper and others) | downloaded from the catalog's hosts by setup or the model manager, checked by sha256 | **no**, see [docs/LICENSES.md](docs/LICENSES.md) |
| Fonts | none: the interface uses the system fonts | no |

## Logo and the Instrument Sans font

The wordmark in the logo files (`docs/assets/logo-*.svg`, and the logo kit) was set in **Instrument Sans** © 2022 The Instrument Sans Project Authors (https://github.com/Instrument/instrument-sans), released under the [SIL Open Font License 1.1](https://openfontlicense.org). In the SVG files the letters are converted to outlines; no font file is part of the repository or of any release. The names "Cloudfree" and "Cloudfree Studio" and the logo are not licensed under Apache-2.0 (see [NOTICE](NOTICE)).

## Desktop app (Windows and Linux installers)

The installers (`.msi`, `.exe`, `.AppImage`, `.deb`) contain the Tauri shell from `desktop/`, compiled with the Rust crates pinned in `desktop/src-tauri/Cargo.lock`: 423 crates from crates.io besides the app itself. `Cargo.lock` lists the crates for every target system, so some of them (for example the `objc2-*` crates for macOS) are not part of the Windows or Linux builds. Licenses as declared by each crate on crates.io:

| License (as declared on crates.io) | Crates |
|---|---|
| Apache-2.0 OR MIT | 243 crates, among them tauri and its plugins, wry, serde, serde_json and windows |
| MIT | 108 crates, among them tokio, webview2-com and the gtk and webkit2gtk bindings |
| Apache-2.0 OR MIT OR Zlib | 20 crates, mostly the `objc2-*` framework bindings for macOS |
| Unicode-3.0 | the ICU4X family: icu_collections, icu_locale_core, icu_normalizer, icu_normalizer_data, icu_properties, icu_properties_data, icu_provider, litemap, potential_utf, tinystr, writeable, yoke, yoke-derive, zerofrom, zerofrom-derive, zerotrie, zerovec, zerovec-derive |
| MIT OR Unlicense | aho-corasick, byteorder, memchr, same-file, walkdir, winapi-util |
| MPL-2.0 | cssparser, cssparser-macros, dtoa-short, option-ext, selectors |
| Apache-2.0 OR Apache-2.0 WITH LLVM-exception OR MIT | linux-raw-sys, rustix, wasi, wasip2, wit-bindgen |
| BSD-3-Clause | alloc-no-stdlib, alloc-stdlib |
| Zlib | foldhash, zlib-rs |
| Apache-2.0 OR BSD-3-Clause OR MIT | num_enum, num_enum_derive |
| Apache-2.0 OR LGPL-2.1-or-later OR MIT | r-efi |
| Apache-2.0 | sync_wrapper, tao |
| 0BSD OR Apache-2.0 OR MIT | adler2 |
| BSD-3-Clause AND MIT | brotli |
| BSD-3-Clause OR MIT | brotli-decompressor |
| Apache-2.0 AND MIT | dpi |
| Apache-2.0 OR CC0-1.0 OR MIT-0 | dunce |
| ISC | libloading |
| Apache-2.0 WITH LLVM-exception | target-lexicon |
| (MIT OR Apache-2.0) AND Unicode-3.0 | unicode-ident |

Where a crate offers a choice (`OR`), this project uses it under the permissive option (MIT or Apache-2.0). The five MPL-2.0 crates (`cssparser`, `cssparser-macros`, `dtoa-short`, `option-ext`, `selectors`) are used unmodified; their source code is available on [crates.io](https://crates.io) under the exact versions in `Cargo.lock`. The license texts of all crates are in their published packages.

The installers do not contain the system web view: on Windows the Microsoft Edge WebView2 Runtime (Microsoft software license; the installer fetches Microsoft's bootstrapper where it is missing), on Linux WebKitGTK and GTK (LGPL) as system libraries. The AppImage may carry some GTK libraries; their licenses are in the AppImage.

## Mac app

The Mac app (`mac-app/`, released as `Cloudfree-<version>-macOS-arm64.zip`) is written in Swift against Apple's system frameworks (AppKit, WebKit, Foundation, Network) and contains no third-party code.

## Interface (npm)

`web/package.json` names these runtime packages; with their dependencies they are 143 packages, all under permissive licenses (139 MIT, 3 ISC, 1 BSD-2-Clause, according to `web/package-lock.json` and the packages' own metadata):

| Package | License | Note |
|---|---|---|
| react, react-dom | MIT | |
| react-markdown, remark-gfm, remark-math, rehype-katex and the unified/micromark packages | MIT | |
| katex | MIT | includes the KaTeX fonts (MIT), which the build copies into `server/static/assets` |
| shiki | MIT | syntax highlighting; the bundled TextMate grammars and themes come from their original projects, mostly under MIT, with their notices in the `@shikijs/langs` and `@shikijs/themes` packages |
| lucide-react | ISC | icons |

The development tools (TypeScript, Vite, Vitest, jsdom, ESLint) are only used to build and test and are not part of the bundle.

## Server (Python)

The server's dependencies are installed from PyPI by `uv sync --frozen` (exact versions in `server/uv.lock`). Main packages: FastAPI, Starlette, uvicorn, sse-starlette, httpx, Pydantic (MIT or BSD-3-Clause), NumPy (BSD-3-Clause), Pillow (MIT-CMU), pillow-heif and pypdf (BSD-3-Clause). On a Mac also MLX and mlx-lm, mlx-vlm, mlx-whisper (MIT) with Hugging Face transformers, tokenizers and safetensors (Apache-2.0), and **mlx-embeddings, which is licensed GPL-3.0**: Studio imports it in its embedding helper process (`embedding_worker.py`) for knowledge on the Mac. It is not redistributed by this project; anyone who distributes a Mac build that includes the server environment must respect the GPL-3.0. Other licenses in the environment include MPL-2.0 (certifi, parts of tqdm), PSF-2.0 (typing_extensions) and Apache-2.0 WITH LLVM-exception (llvmlite).

## Downloaded, not bundled

The engines, upscalers and models in `server/src/studio_server/catalog.json` are never part of the repository or the release files. Setup and the model manager download them from the catalog's hosts (Hugging Face, GitHub releases, static.libnnc.org) only when you start a download, and check every file by sha256. Their licenses, including the GPL-3.0 of the Draw Things engine, the MIT license of llama.cpp and stable-diffusion.cpp, the BSD-3-Clause license of Real-ESRGAN and the *Qwen Research License* of Qwen Image 2.1, are listed in [docs/LICENSES.md](docs/LICENSES.md). The CI workflows also download pinned test builds and small test models; they never leave GitHub's runners.
