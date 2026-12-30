"""Unpacks the release zip like a user would, starts the .exe hidden with a small film and checks that it opens it.

    .venv\\Scripts\\python smoke_test.py build/VideoReview-v1.0-windows.zip
"""
import os
import subprocess
import sys
import tempfile
import time
import zipfile
from fractions import Fraction
from pathlib import Path

import av
import numpy as np

SECONDS = 40


def make_film(path):
    with av.open(str(path), "w") as film:
        video = film.add_stream("libx264", rate=30)
        video.width, video.height, video.pix_fmt = 320, 180, "yuv420p"
        audio = film.add_stream("aac", rate=48000)
        for number in range(60):
            picture = av.VideoFrame.from_ndarray(np.full((180, 320, 3), number * 4, np.uint8), format="rgb24")
            film.mux(video.encode(picture))
        for number in range(90):
            sound = av.AudioFrame.from_ndarray(np.zeros((2, 1024), np.float32), format="fltp", layout="stereo")
            sound.sample_rate, sound.pts, sound.time_base = 48000, number * 1024, Fraction(1, 48000)
            film.mux(audio.encode(sound))
        film.mux(video.encode(None))
        film.mux(audio.encode(None))


def main(package):
    folder = Path(tempfile.mkdtemp(prefix="smoke_"))
    with zipfile.ZipFile(package) as archive:
        archive.extractall(folder)
    film, temp = folder / "film.mp4", folder / "temp"
    temp.mkdir()
    make_film(film)
    app = subprocess.Popen([str(folder / "VideoReview" / "VideoReview.exe"), str(film)],
                           env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "TMPDIR": str(temp)})
    try:
        # The app locks the film and its notes file once the film is open. It sends no other sign to the outside.
        for _ in range(SECONDS * 2):
            if len(list(temp.glob("video-review-*.lock"))) == 2:
                break
            if app.poll() is not None:
                raise SystemExit(f"The app ended with code {app.returncode}")
            time.sleep(0.5)
        else:
            raise SystemExit(f"The app did not open the film within {SECONDS} seconds")
        time.sleep(2)
        if app.poll() is not None:
            raise SystemExit(f"The app ended with code {app.returncode} after opening the film")
    finally:
        app.kill()
        app.wait()
    print("The app starts and opens a film.")


if __name__ == "__main__":
    main(sys.argv[1])
