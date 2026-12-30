"""Packs the app that build.py made into a zip for the Releases page, together with all licence texts.

    .venv\\Scripts\\python build.py
    .venv\\Scripts\\python release.py v1.0      -> build/VideoReview-v1.0-windows.zip

Then test it with smoke_test.py and upload it on the Releases page.
"""
import importlib.metadata
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
APP = HERE / "build" / "dist" / "VideoReview"
PYTHON_PACKAGES = ["av", "numpy", "sounddevice", "cffi", "pyinstaller"]  # those whose texts come with the package


def is_needed(path):
    """Left out: sound libraries for other systems and with ASIO, and Qt's OpenGL replacement. The app uses none."""
    if path.parent.name == "portaudio-binaries":
        return path.name == "libportaudio64bit.dll"
    return path.name != "opengl32sw.dll"


def package_licences():
    """[(name in the zip, file)] of Python itself and the packages, as installed here."""
    found = [("Python.txt", Path(sys.base_prefix) / "LICENSE.txt")]
    for package in PYTHON_PACKAGES:
        texts = [file for file in importlib.metadata.files(package) if "licenses" in file.parts
                 and "__pycache__" not in file.parts]  # made by pip, with this PC's paths in them
        if not texts:
            raise SystemExit(f"No licence text found for {package}")
        for file in texts:
            inside = "/".join(file.parts[file.parts.index("licenses") + 1:])
            found.append((f"{package}/{inside}", Path(file.locate())))
    return found


def main(version):
    target = HERE / "build" / f"VideoReview-{version}-windows.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in sorted(APP.rglob("*")):
            if path.is_file() and is_needed(path):
                archive.write(path, f"VideoReview/{path.relative_to(APP).as_posix()}")
        for name in ("README.md", "LICENSE", "THIRD_PARTY.md"):
            archive.write(HERE / name, f"VideoReview/{name}")
        for path in sorted((HERE / "licenses").iterdir()):
            archive.write(path, f"VideoReview/licenses/{path.name}")
        for name, path in package_licences():
            archive.write(path, f"VideoReview/licenses/python-packages/{name}")
    print(f"{target}  {target.stat().st_size / 1e6:.0f} MB")


if __name__ == "__main__":
    main(sys.argv[1])
