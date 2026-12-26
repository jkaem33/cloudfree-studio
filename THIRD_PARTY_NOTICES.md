# Third-party notices

Studio's own code is under the [Apache License 2.0](LICENSE) (see also [NOTICE](NOTICE)). This file names what the release files contain from other projects. Models and engines are not part of the release files; [docs/LICENSES.md](docs/LICENSES.md) lists them. As of 22 December 2026, for version 3.0.0. The license files inside each package decide.

**Important for anyone who passes the release files on:** the packages for Mac, Windows and Linux contain libraries under the GNU General Public License (GPL). From 3.0.0 on, each package as a whole is passed on under the GPL, version 3. See [Libraries under the GPL](#libraries-under-the-gpl).

## Summary

| What | In the release files | In a source install |
|---|---|---|
| Studio's code, icons and logo | yes | yes, from the repository |
| Rust crates of the desktop app | Windows and Linux only | no |
| CPython 3.13 and the Python packages of the server | yes, under `runtime/` | downloaded from PyPI by `uv sync` |
| npm packages of the interface | yes, built into `server/static`; their license files are in `notices/` | downloaded by `npm ci` |
| Engines and models | no, downloaded when you ask for it | no, downloaded when you ask for it |
| Fonts | the KaTeX fonts for formulas and the replacement fonts of PDF.js for PDF files without their own; everything else uses the system fonts | the same |

## Logo and the Bricolage Grotesque font

The wordmark in the logo files (`docs/assets/logo-*.svg`, and the logo kit) was set in **Bricolage Grotesque** © 2022 The Bricolage Grotesque Project Authors (https://github.com/ateliertriay/bricolage), released under the [SIL Open Font License 1.1](https://openfontlicense.org). In the SVG files the letters are converted to outlines; no font file is part of the repository or of any release. The names "Cloudfree" and "Cloudfree Studio" and the logo are not licensed under Apache-2.0 (see [NOTICE](NOTICE)).

## Desktop app (Windows and Linux installers)

Besides the shared parts below, the installers (`.msi`, `.exe`, `.AppImage`, `.deb`) contain the Tauri shell from `desktop/`, compiled with the Rust crates pinned in `desktop/src-tauri/Cargo.lock`: 423 crates from crates.io besides the app itself. `Cargo.lock` lists the crates for every target system, so some of them (for example the `objc2-*` crates for macOS) are not part of the Windows or Linux builds. Licenses as declared by each crate on crates.io:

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

The Mac app (`Cloudfree-<version>-macOS-arm64.zip`) is written in Swift and uses only Apple's system frameworks. It also contains the Python runtime and the interface described below.

## Interface (npm)

`web/package.json` names these runtime packages; with their dependencies they are 156 packages, all under permissive licenses (147 MIT, 4 ISC, 2 Apache-2.0, 1 BSD-2-Clause, 1 MIT and Zlib, and JSZip, which offers a choice, see below; according to `web/package-lock.json`):

| Package | License | Note |
|---|---|---|
| react, react-dom | MIT | |
| react-markdown, remark-gfm, remark-math, rehype-katex and the unified/micromark packages | MIT | |
| katex | MIT | includes the KaTeX fonts (MIT), which the build copies into `server/static/assets` |
| shiki | MIT | syntax highlighting; the bundled TextMate grammars and themes come from their original projects, mostly under MIT, with their notices in the `@shikijs/langs` and `@shikijs/themes` packages |
| lucide-react | ISC | icons |
| pdfjs-dist (PDF.js by Mozilla) | Apache-2.0 | shows PDF files. The build copies these parts with their license files into `server/static/assets/pdfjs-<version>/`: Adobe's character maps (BSD-3-Clause), the Foxit fonts (BSD-3-Clause) for PDF files without their own fonts, and the decoders for JBIG2 (PDFium, BSD-3-Clause) and JPEG 2000 (OpenJPEG, BSD-2-Clause). It leaves out the Liberation Sans fonts of the package (GPL-2.0 with exceptions): a font of the system takes their place. Its files contain core-js 3.51.0 (MIT, © 2013–2025 Denis Pushkarev, 2025–2026 CoreJS Company); the text is in [scripts/licenses/core-js.txt](scripts/licenses/core-js.txt), in the release files in `notices/node_modules/pdfjs-dist/` |
| docx-preview | Apache-2.0 | shows Word files |
| jszip | MIT or GPL-3.0-or-later; used here under MIT | unpacks Word files, also for docx-preview; its dependency pako is under MIT and Zlib |

npm also installs `@napi-rs/canvas` (MIT) with pdfjs-dist. Only Node.js uses it, it is not part of the bundle and not in the count above.

The development tools (TypeScript, Vite, Vitest, jsdom, ESLint) are only used to build and test and are not part of the bundle.

## Server (Python)

The release files contain CPython 3.13 (PSF license) and the packages from `server/uv.lock` for the system they are built for. The metadata and license files of each package are in its `*.dist-info` folder under `runtime/`. Texts that a package leaves out are in `notices/python/`, with `LIST.txt` as the overview. The main ones:

| Package | License of the package itself |
|---|---|
| FastAPI, uvicorn, sse-starlette, httpx, Pydantic, Starlette | MIT or BSD-3-Clause |
| NumPy, SciPy, pypdf | BSD-3-Clause |
| Windows and Linux only: pypdfium2 5.16 (pages of scanned PDFs) | Apache-2.0 or BSD-3-Clause; the wheel contains PDFium (BSD-3-Clause, Apache-2.0) and its libraries, with their license texts |
| Pillow | MIT-CMU |
| pillow-heif (HEIC photos) | BSD-3-Clause; the wheel contains GPL and LGPL libraries, see below |
| ONNX Runtime | MIT |
| sherpa-onnx, sherpa-onnx-core 2.0.4 (speech) | Apache-2.0 |
| espeakng-loader 0.2.4 (phonemes for the Piper voices) | MIT; the wheel contains eSpeak NG, see below |
| certifi, tqdm | MPL-2.0 (tqdm also MIT) |
| Mac only: MLX, mlx-lm, mlx-vlm, mlx-audio, mlx-whisper | MIT |
| tokenizers | Apache-2.0 |
| Mac only: transformers, safetensors | Apache-2.0 |
| PyAV 19.1 (video) | BSD-3-Clause; the wheel contains FFmpeg and GPL libraries, see below |
| Mac only: OpenCV | Apache-2.0; the wheel contains FFmpeg under the LGPL |

## Libraries under the GPL

Checked on 22 and 23 December 2026 in the packages for macOS, Windows and Linux (x64) that `server/uv.lock` names: file lists and version texts, on the Mac also `otool` and `nm`. The file names are those of the Mac.

| Library | Inside | License | What the check showed |
|---|---|---|---|
| x264 (`libx264.165.dylib`) | PyAV | GPL-2.0-or-later | FFmpeg's `libavcodec` in this wheel links it and was configured with `--enable-libx264` |
| x265 (`libx265.217.dylib`) | PyAV and pillow-heif | GPL-2.0-or-later | `libavcodec` links it (`--enable-libx265`). pillow-heif states for its binary wheels on every system: "GPLv2, due to base library licenses" |
| eSpeak NG 1.52.0 (`libespeak-ng.dylib`) | espeakng-loader | GPL-3.0-or-later | checked on 26 December 2026: the wheel brings the library and its data; its build script takes them from the tag 1.52.0. The wheel has no license file. sherpa-onnx contains eSpeak NG no longer since version 2 |

FFmpeg itself reports "LGPL version 3 or later" in the PyAV wheel, although x264 and x265 are linked. libheif and libde265 in pillow-heif are under the LGPL-3.0. Also under the LGPL: LAME, FriBidi, alsa-lib and GnuTLS with its libraries inside PyAV (some only on Linux), libiconv (Windows), alsa-lib inside sherpa-onnx (Linux), FFmpeg inside OpenCV and libquadmath inside SciPy (both only on a Mac).

On a Mac, Studio does not need x264 or x265 for its own work: it writes H.264 with Apple's VideoToolbox and VP8 with libvpx. On Windows and Linux it writes H.264 with x264. x265 is there only because the published wheels contain it.

**What this means**

- **If you use Studio:** nothing changes. The GPL does not restrict use.
- **If you build from source for yourself:** the packages come from PyPI to your computer. You pass nothing on.
- **If you pass a release file on:** the package as a whole is under the GPL-3.0. That is the license all parts fit under: x264 and x265 allow version 3 as well, eSpeak NG asks for it, and Apache-2.0, MIT, BSD, LGPL and MPL parts may be part of such a work. Every package contains `PACKAGE-LICENSE.md` and the text of the license. Pass them on too, and give access to the source code.
- **If you use only Studio's own code** from the repository, the Apache License 2.0 applies, without the GPL.

**Source code.** Each release from 3.0.0 on has two more files: `Cloudfree-Studio-<version>-source.tar` with Studio, its build scripts and the source code of the GPL and LGPL libraries above, and `Cloudfree-Studio-<version>-appimage-source.tar` with the system libraries inside the AppImage. The exact archives with their checksums are in [scripts/sources.json](scripts/sources.json); they come from the build scripts of each wheel. The small program at the start of the AppImage is the [type2 runtime](https://github.com/AppImage/type2-runtime) (MIT, with libfuse under the LGPL-2.1).

**Not reviewed by a lawyer.** One point stays open: `regex` (Mac only) also names the old CNRI license of Python 1.6, which the Free Software Foundation counts as not compatible with the GPL in one of its versions. The same code is part of Python itself, whose license is compatible.

Up to 2.2.0 this file said that no Python package was under the GPL. That was wrong: pillow-heif has contained x265 all along.

## Downloaded, not bundled

The engines and models in `server/src/studio_server/catalog.json` are never part of the repository or the release files. Setup and the Models page download them from Hugging Face, GitHub or static.libnnc.org when you ask for it, and check every file by sha256. Their licenses are in [docs/LICENSES.md](docs/LICENSES.md).

Three packages build on work this file should credit:

- **ACE-Step 1.5** uses the ONNX files by [shreyask](https://huggingface.co/shreyask/ACE-Step-v1.5-ONNX) with data from [ACE-Step](https://huggingface.co/ACE-Step/Ace-Step1.5). The way Studio calls them was checked against [ai-music-js](https://github.com/Emb1ter/ai-music-js).
- **Wav2Lip** uses the [96-pixel ONNX export](https://huggingface.co/facefusion/models-3.0.0/blob/main/wav2lip_96.onnx) by facefusion.
- **MiniMax H3** © 2026 MiniMax. All rights reserved.

The tests on GitHub also download pinned engine builds and small test models. They never leave GitHub's computers.
