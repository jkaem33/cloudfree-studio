# License of this package

This package as a whole is passed on under the **GNU General Public License, version 3** (`GPL-3.0.txt` in this folder), because the server loads libraries that are under the GPL: x264 and x265 (GPL-2.0-or-later) and eSpeak NG (GPL-3.0-or-later). There is no warranty, as far as the law permits; see sections 15 and 16 of that license.

- **Using it:** no conditions. The GPL does not restrict what you use the program for, at home or at work.
- **What you make with it is yours.** The license covers the program, not your texts, pictures, videos or sound.
- **Passing it on,** changed or unchanged: under the same license, with this file, the license texts and access to the source code.

## Source code

It is on the page of the same release: https://github.com/jkaem33/cloudfree-studio/releases

- `Cloudfree-Studio-<version>-source.tar`: Studio, the scripts that build the packages, and the GPL and LGPL libraries of the server.
- `Cloudfree-Studio-<version>-appimage-source.tar`: the system libraries inside the Linux AppImage.

## The parts keep their own licenses

- Studio's own code is under the Apache License 2.0 (`LICENSE`, `NOTICE`). Taken from the repository, without the libraries above, you can use it under that license alone.
- The other parts are listed in `THIRD_PARTY_NOTICES.md`; the texts are in `notices/` and in the folders of the packages under `runtime/`.
- Models and engines are not in this package. They are separate programs and files that you download in the app, under licenses of their own (`docs/LICENSES.md`).

The names "Cloudfree" and "Cloudfree Studio" are not licensed (section 7 e of the GPL, section 6 of the Apache License). You may pass on the logo as part of this package.
