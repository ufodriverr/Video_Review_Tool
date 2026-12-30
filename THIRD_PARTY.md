# Parts made by others

The source code of Video Review Tool is under the [MIT licence](LICENSE).

The zip on the Releases page also contains the libraries below. Two of them, x264 and x265, are under the GPL. **The zip as
a whole is therefore under the [GNU GPL, version 3](licenses/GPL-3.0.txt)**: you may use it for anything, and pass it on
together with these notes. The licence texts are in `licenses/`; those of Python and its packages are only in the zip, in
`licenses/python-packages/`.

## Sources

| Part | Version | Licence | Source |
|---|---|---|---|
| Video Review Tool | the tag of the release | MIT | https://github.com/ufodriverr/Video_Review_Tool |
| Python | 3.11 | PSF | https://www.python.org/downloads/source/ |
| Qt (Core, Gui, Widgets, Svg, Network) | 6.12.1 | LGPL-3.0 | https://download.qt.io/official_releases/qt/6.12/6.12.1/ |
| PySide6 and Shiboken | 6.12.1 | LGPL-3.0 | https://download.qt.io/official_releases/QtForPython/pyside6/ |
| PyAV | 17.1.0 | BSD-3-Clause | https://github.com/PyAV-Org/PyAV/tree/v17.1.0 |
| NumPy | 2.4.6 | BSD-3-Clause and others | https://github.com/numpy/numpy/tree/v2.4.6 |
| sounddevice | 0.5.6 | MIT | https://github.com/spatialaudio/python-sounddevice |
| PortAudio | | MIT | https://github.com/PortAudio/portaudio |
| cffi | 2.1.1 | MIT | https://github.com/python-cffi/cffi |
| PyInstaller (the starter in the .exe) | 6.22.3 | GPL-2.0-or-later with an exception for the apps it packs | https://github.com/pyinstaller/pyinstaller/tree/v6.22.3 |

FFmpeg and the libraries in it come ready built with PyAV. The scripts that build them, with all changes to them, are at
https://github.com/PyAV-Org/pyav-ffmpeg/tree/8.1.1-2. Their sources:

| Part | Licence | Source |
|---|---|---|
| FFmpeg 8.1.1 | LGPL-3.0-or-later | https://ffmpeg.org/releases/ffmpeg-8.1.1.tar.xz |
| x264 | GPL-2.0-or-later | https://code.videolan.org/videolan/x264/-/archive/b35605ace3ddf7c1a5d67a2eb553f034aef41d55/x264-b35605ace3ddf7c1a5d67a2eb553f034aef41d55.tar.bz2 |
| x265 4.2 | GPL-2.0-or-later | https://bitbucket.org/multicoreware/x265_git/downloads/x265_4.2.tar.gz |
| LAME 3.100 | LGPL-2.0-or-later | http://deb.debian.org/debian/pool/main/l/lame/lame_3.100.orig.tar.gz |
| opencore-amr 0.1.6 | Apache-2.0 | https://downloads.sourceforge.net/project/opencore-amr/opencore-amr/opencore-amr-0.1.6.tar.gz |
| dav1d 1.5.3 | BSD-2-Clause | https://code.videolan.org/videolan/dav1d/-/archive/1.5.3/dav1d-1.5.3.tar.bz2 |
| SVT-AV1 4.1.0 | BSD-3-Clause-Clear, AOM patent licence | https://gitlab.com/AOMediaCodec/SVT-AV1/-/archive/v4.1.0/SVT-AV1-v4.1.0.tar.bz2 |
| libvpx 1.16.0 | BSD-3-Clause | https://github.com/webmproject/libvpx/archive/refs/tags/v1.16.0.tar.gz |
| libwebp 1.6.0 | BSD-3-Clause | https://github.com/webmproject/libwebp/archive/refs/tags/v1.6.0.tar.gz |
| Opus 1.6.1 | BSD-3-Clause | https://github.com/xiph/opus/archive/refs/tags/v1.6.1.tar.gz |
| libvpl 2.16.0 | MIT | https://github.com/intel/libvpl/archive/refs/tags/v2.16.0.tar.gz |
| nv-codec-headers 13.0.19.0 | MIT | https://github.com/FFmpeg/nv-codec-headers/archive/refs/tags/n13.0.19.0.tar.gz |
| AMF headers 1.5.0 | MIT | https://github.com/GPUOpen-LibrariesAndSDKs/AMF/releases/download/v1.5.0/AMF-headers-v1.5.0.tar.gz |
| zlib | zlib | https://zlib.net |
| GNU libiconv | LGPL-2.1-or-later | https://ftp.gnu.org/gnu/libiconv/ |
| GCC runtime (libgcc, libstdc++) | GPL-3.0 with the GCC runtime exception | https://ftp.gnu.org/gnu/gcc/ |
| winpthreads | MIT and BSD | https://github.com/mingw-w64/mingw-w64 |
