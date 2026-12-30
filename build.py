"""Makes VideoReview.exe in this folder. Only needed after changing the code; close the app first.

    python -m venv .venv
    .venv\\Scripts\\python -m pip install -r requirements.txt
    .venv\\Scripts\\python build.py
"""
import shutil
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPolygonF

HERE = Path(__file__).resolve().parent
BUILD = HERE / "build"  # git-ignored, can be thrown away


def make_icon(path):
    image = QImage(256, 256, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#2f5f94"))
    painter.drawRoundedRect(QRectF(8, 8, 240, 240), 44, 44)
    painter.setBrush(QColor("white"))
    painter.drawPolygon(QPolygonF([QPointF(92, 56), QPointF(92, 168), QPointF(188, 112)]))
    painter.setBrush(QColor("#3fb96b"))
    painter.drawRoundedRect(QRectF(40, 192, 100, 22), 8, 8)
    painter.setBrush(QColor("#e5534b"))
    painter.drawRoundedRect(QRectF(152, 192, 64, 22), 8, 8)
    painter.end()
    image.save(str(path))


def main():
    BUILD.mkdir(exist_ok=True)
    make_icon(BUILD / "icon.ico")
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--log-level", "WARN", "--windowed",
                    "--name", "VideoReview", "--icon", str(BUILD / "icon.ico"),
                    "--distpath", str(BUILD / "dist"), "--workpath", str(BUILD / "work"), "--specpath", str(BUILD),
                    str(HERE / "app.py")], check=True)
    # Copied over the old one, nothing is deleted.
    shutil.copytree(BUILD / "dist" / "VideoReview", HERE, dirs_exist_ok=True)
    print("Done:", HERE / "VideoReview.exe")


if __name__ == "__main__":
    main()
