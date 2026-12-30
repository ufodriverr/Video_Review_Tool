"""The notes of one video and their files on disk. No window code here.

<video>_notes.json         next to the video: the source of truth
<video>_notes_files/       next to it, made by the first save
    notes.md               the same for reading
    previous.json          the version before the last save, in case the notes file gets damaged
    drawings/              note03_frame002460_plain.png, ..._painted.png, ..._strokes.json (to change it later)
    images/                note03_image1.png (copies of the attached images)
    removed/               files of deleted notes, drawings and images; not part of the notes
"""
import json
import os
import shutil
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import numpy as np
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPolygonF

FORMAT, VERSION = "video-review", 1
WORKED, PROBLEM = "worked", "problem"


class ReviewError(Exception):
    """The text is shown to the user."""


@dataclass(eq=False)  # two notes are never "the same", even with equal content
class Note:
    id: int
    start: int  # frame
    end: int | None  # last frame of a from-to note (it belongs to the note), None for one moment
    tag: str | None = None  # WORKED, PROBLEM or None
    text: str = ""
    drawings: dict = field(default_factory=dict)  # frame -> list of strokes, see draw_strokes
    images: list = field(default_factory=list)  # {"file": "images/...", "original_name": "..."}

    @property
    def last(self):
        return self.start if self.end is None else self.end

    def covers(self, frame):
        return self.start <= frame <= self.last


def drawing_files(note_id, frame):
    base = f"drawings/note{note_id:02d}_frame{frame:06d}"
    return {"plain": f"{base}_plain.png", "painted": f"{base}_painted.png", "strokes": f"{base}_strokes.json"}


# ---- strokes: {"tool": "pen" or "eraser", "color": "#rrggbb", "width": pixels, "points": [[x, y], ...]}

def draw_stroke(layer, stroke):
    painter = QPainter(layer)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    if stroke["tool"] == "eraser":
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
    painter.setPen(QPen(QColor(stroke["color"]), stroke["width"], Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                        Qt.PenJoinStyle.RoundJoin))
    points = [QPointF(x, y) for x, y in stroke["points"]]
    if all(point == points[0] for point in points):
        painter.drawPoint(points[0])
    else:
        painter.drawPolyline(QPolygonF(points))
    painter.end()


def draw_strokes(size, strokes):
    """The painted layer alone, transparent where nothing is painted."""
    layer = QImage(size, QImage.Format.Format_ARGB32_Premultiplied)
    layer.fill(Qt.GlobalColor.transparent)
    for stroke in strokes:
        draw_stroke(layer, stroke)
    return layer


def is_blank(size, strokes):
    """True when nothing is left to see, also when everything was rubbed out."""
    layer = draw_strokes(size, strokes)  # must live as long as its bytes are read
    return not np.frombuffer(layer.constBits(), np.uint8).any()


def painted_over(plain, strokes):
    picture = plain.copy()
    painter = QPainter(picture)
    painter.drawImage(0, 0, draw_strokes(plain.size(), strokes))
    painter.end()
    return picture


# ---- times

def time_text(seconds):
    ms = round(seconds * 1000)
    minutes, ms = divmod(ms, 60000)
    text = f"{minutes % 60}:{ms // 1000:02d}.{ms % 1000:03d}"
    return f"{minutes // 60}:{text.zfill(9)}" if minutes >= 60 else text


def parse_time(text):
    """Seconds from "1:42", "1:42.5", "102.5" or "1:02:03"; None when it is not a time."""
    try:
        parts = [float(part.replace(",", ".")) for part in text.strip().split(":")]
    except ValueError:
        return None
    if len(parts) > 3 or any(part < 0 for part in parts):
        return None
    seconds = 0.0
    for part in parts:
        seconds = seconds * 60 + part
    return seconds


# ---- files

def write_safely(path, data):
    """The old file stays whole until the new one is completely on the disk."""
    new = path.with_name(path.name + ".new")
    with open(new, "wb") as file:
        file.write(data)
        file.flush()
        os.fsync(file.fileno())
    os.replace(new, path)


def save_png(image, path):
    new = path.with_name(path.name + ".new")
    if not image.save(str(new), "PNG", 80):  # 80: a little larger file, four times faster
        raise OSError(f"cannot write {path}")
    os.replace(new, path)


def files_folder(notes_file):
    """The folder with the pictures of a notes file, always next to it."""
    return notes_file.with_name(notes_file.stem + "_files")


def own_notes_file(video):
    return video.with_name(video.name + "_notes.json")


def notes_file_for(video):
    """<name>_notes.json next to the video. If that belongs to something else (film.mov next to film.mp4, or a
    file that is not from this app), <name.ending>_notes.json."""
    short, own = video.with_name(video.stem + "_notes.json"), own_notes_file(video)
    return own if own.exists() or _is_taken(short, video) else short


def _is_taken(notes_file, video):
    if not notes_file.exists():
        return False
    try:
        saved = json.loads(notes_file.read_text("utf-8"))
        owner = saved["video"]["file"] if saved["format"] == FORMAT else None
        owner_path, owner_size = Path(saved["video"]["path"]), saved["video"]["size_bytes"]
    except (ValueError, KeyError, TypeError):
        owner = None
    if owner is None:  # damaged notes of this app still have their folder; a file of something else has none
        return not files_folder(notes_file).exists()
    if owner.lower() == video.name.lower():
        return False
    # Notes with another film's name: its own when it was renamed, so that film is gone or is the same one elsewhere.
    return video.with_name(owner).exists() or (owner_path.exists() and video.stat().st_size != owner_size)


def video_of(notes_file):
    """The video that a notes file belongs to: next to it, one folder up, or where it was when it was saved.
    Notes with the usual name belong to the film next to them, also when it was rendered again. With a name from
    "Save as" it is the first film of the right size: another film with that name may lie there."""
    try:
        saved = json.loads(notes_file.read_text("utf-8"))
        if saved["format"] != FORMAT:
            raise ValueError
        name, path, size = saved["video"]["file"], saved["video"]["path"], saved["video"]["size_bytes"]
        version, is_old_kind = saved["version"], "files_folder" not in saved
    except (ValueError, KeyError, TypeError) as error:
        raise ReviewError("This is not a notes file of this app.") from error
    _check_version(version)
    if is_old_kind and notes_file.name == "review.json" and not notes_file.parent.name.endswith("_review"):
        raise ReviewError("These are old notes that were put aside. To use them, give their folder the name "
                          f"{Path(name).stem}_review next to the video, and open the video.")
    beside = notes_file.with_name(name)
    if beside.exists() and notes_file in (beside.with_name(beside.stem + "_notes.json"), own_notes_file(beside)):
        return beside
    found = [video for video in (beside, notes_file.parent.parent / name, Path(path))
             if video.exists()]
    if not found:
        raise ReviewError(f"The video of these notes was not found:\n{path}")
    return next((video for video in found if video.stat().st_size == size), found[0])


def _check_version(version):
    if version > VERSION:
        raise ReviewError("These notes were made with a newer version of the app.")


def _read_notes(path):
    """The content of a notes file, or None when it is damaged."""
    try:
        saved = json.loads(path.read_text("utf-8"))
        saved["version"], saved["video"]["file"], saved["notes"], saved["next_note_id"], saved["saved_at"]
    except (ValueError, KeyError, TypeError):
        return None
    return saved


def old_notes_for(video, warnings):
    """Until 2026-12-30 the notes were in <video>_review/review.json. That file, or the version before it when it is
    damaged, or None."""
    for folder in (video.with_name(video.name + "_review"), video.with_name(video.stem + "_review")):
        for file in (folder / "review.json", folder / "review.previous.json"):
            if not file.exists():
                continue
            saved = _read_notes(file)
            if saved is None:
                warnings.append(f"{file.name} in {folder.name} is damaged. "
                                "The version before it is used if there is one.")
                continue
            owner = saved["video"]["file"]
            is_others = owner.lower() != video.name.lower() and video.with_name(owner).exists()
            return None if is_others else file
    return None


def _copy_pictures(source, target):
    for kind in ("drawings", "images", "removed"):
        if (source / kind).is_dir():
            shutil.copytree(source / kind, target / kind, dirs_exist_ok=True)


def keep_aside(notes_file):
    """Give a notes file and its folder another name; together they can still be opened. Returns the new path."""
    aside = notes_file.with_name(f"{notes_file.stem}_old_{datetime.now():%Y%m%d-%H%M%S}.json")
    _rename_notes(notes_file, aside)
    return aside


def _rename_notes(old, new):
    """The file and its folder, or neither."""
    old.rename(new)
    try:
        if files_folder(old).exists():
            files_folder(old).rename(files_folder(new))
    except OSError:
        new.rename(old)
        raise


def _files_of(entries):
    """All files that the notes in a notes file name."""
    return {name for note in entries for name in
            [image["file"] for image in note["images"]]
            + [drawing[kind] for drawing in note["drawings"] for kind in ("plain", "painted", "strokes")]}


class Review:
    def __init__(self, video, notes_file, info, times):
        """info: width, height, fps, variable_frame_rate, frame_count, duration."""
        self.video = Path(video)
        self.info = {"file": self.video.name, "path": str(self.video), **info,
                     "size_bytes": self.video.stat().st_size}
        self.times = times
        self.file = Path(notes_file)
        self.saved_at = None  # when the loaded notes were saved, None when there were none
        self.taken_over_from = None  # the old <video>_review folder, when the notes came from there
        self.notes = []
        self.next_id = 1
        self.reviewed_video = self.info  # what the saved notes were made with
        self.warnings = []  # what went wrong while loading, for the user
        self._images_change = threading.Lock()  # copying an image in and tidying up must not mix
        self._writer = ThreadPoolExecutor(1)  # all writing after loading happens here, in order
        self._load()

    @property
    def folder(self):
        return files_folder(self.file)

    # ---- reading

    def _load(self):
        if not self.file.exists():
            self._take_over_old_folder()
        saved = self._read_saved()
        if saved is None:
            return
        _check_version(saved["version"])
        self.saved_at = saved["saved_at"]
        self.reviewed_video = saved["video"]
        self.next_id = saved["next_note_id"]
        self._bring_back(_files_of(saved["notes"]))
        for entry in saved["notes"]:
            note = Note(entry["id"], entry["start_frame"], entry["end_frame"], entry["tag"], entry["text"],
                        images=entry["images"])
            for drawing in entry["drawings"]:
                try:
                    strokes = json.loads((self.folder / drawing["strokes"]).read_text("utf-8"))
                except (OSError, ValueError):
                    self.warnings.append(f"The drawing on frame {drawing['frame']} of note {note.id} cannot be read.")
                else:
                    note.drawings[drawing["frame"]] = strokes
            self.notes.append(note)

    def _take_over_old_folder(self):
        """Copies; the old folder stays as it is. The notes file comes last, so a copy that was cut off starts again."""
        old = old_notes_for(self.video, self.warnings)
        if old:
            _copy_pictures(old.parent, self.folder)
            write_safely(self.file, old.read_bytes())
            self.taken_over_from = old.parent

    def _read_saved(self):
        """The notes file, or the version before it when it is damaged. A damaged file is kept under another name."""
        if not self.file.exists():
            return None
        for path in (self.file, self.folder / "previous.json"):
            if not path.exists():
                continue
            saved = _read_notes(path)
            if saved is None:
                aside = path.with_name(f"{path.stem}.damaged-{datetime.now():%Y%m%d-%H%M%S}.json")
                os.replace(path, aside)
                self.warnings.append(f"{path.name} was damaged. It was kept as {aside.name}, "
                                     "and the version before it is used if there is one.")
                continue
            if path != self.file:
                write_safely(self.file, path.read_bytes())
            return saved
        return None

    @property
    def video_changed(self):
        """True when the file is not the one the notes were made with (rendered again under the same name)."""
        return any(self.reviewed_video[key] != self.info[key] for key in ("frame_count", "size_bytes"))

    def set_aside(self):
        """Keep the old notes under another name and start empty."""
        keep_aside(self.file)
        self.notes, self.next_id, self.reviewed_video = [], 1, self.info

    def move_to(self, notes_file):
        """Go on in another notes file, with copies of all pictures. The file until now stays as it was last saved.
        Notes that were there before get another name, which is returned. Call it with nothing left to write."""
        folder, aside = files_folder(notes_file), None
        if folder.exists() and not notes_file.exists():
            raise OSError(f"the folder {folder.name} is there already. Choose another name.")
        copy = folder.with_name(folder.name + ".new")  # when copying fails, nothing else was touched yet
        copy.mkdir(exist_ok=True)
        _copy_pictures(self.folder, copy)
        if notes_file.exists():
            aside = keep_aside(notes_file)
        try:
            copy.rename(folder)
        except OSError:
            if aside:
                _rename_notes(aside, notes_file)
            raise
        self.file = notes_file
        return aside

    def markdown_is_old(self):
        """True when the PC went off after the notes file was written and before notes.md was."""
        try:
            return bool(self.notes) and self._markdown(self._content()) != (
                self.folder / "notes.md").read_text("utf-8")
        except (OSError, ValueError):
            return True

    def unpainted(self):
        """Drawings whose pictures are missing or older than their strokes (the PC went off while saving)."""
        found = []
        for note in self.notes:
            for frame in note.drawings:
                files = {kind: self.folder / name for kind, name in drawing_files(note.id, frame).items()}
                if (not files["plain"].exists() or not files["painted"].exists()
                        or files["painted"].stat().st_mtime < files["strokes"].stat().st_mtime):
                    found.append((note, frame))
        return found

    # ---- changing

    def add_note(self, start, end=None):
        if end is not None and end < start:
            start, end = end, start
        note = Note(self.next_id, start, end)
        self.next_id += 1
        self.notes.append(note)
        return note

    def in_order(self):
        return sorted(self.notes, key=lambda note: (note.start, note.last, note.id))

    def attach(self, note, source, original_name):
        """source: path of an image file, or a QImage from the clipboard. Copied at once."""
        with self._images_change:
            return self._attach(note, source, original_name)

    def _attach(self, note, source, original_name):
        folder = self.folder / "images"
        folder.mkdir(parents=True, exist_ok=True)
        ending = ".png" if isinstance(source, QImage) else Path(source).suffix.lower()
        number = 1
        while any(folder.glob(f"note{note.id:02d}_image{number}.*")) or any(
                (self.folder / "removed").glob(f"note{note.id:02d}_image{number}.*")):
            number += 1
        target = folder / f"note{note.id:02d}_image{number}{ending}"
        if isinstance(source, QImage):
            save_png(source, target)
        else:
            shutil.copyfile(source, target)
        image = {"file": f"images/{target.name}", "original_name": original_name}
        note.images.append(image)
        return image

    # ---- writing

    def save(self, drawings, done):
        """Write everything as it is now. drawings: [(note, frame, plain QImage)] whose pictures changed.
        done(error text or None, drawings) is called from the writer thread."""
        pictures = [(drawing_files(note.id, frame), list(note.drawings[frame]), plain)
                    for note, frame, plain in drawings]
        content = self._content()
        data = json.dumps(content, ensure_ascii=False, indent=1).encode("utf-8")
        markdown = self._markdown(content).encode("utf-8")
        used = _files_of(content["notes"])

        def write():
            try:
                self._write(pictures, data, markdown, used)
            except OSError as error:
                done(str(error), drawings)
            else:
                done(None, drawings)

        self._writer.submit(write)

    def _write(self, pictures, data, markdown, used):
        for name in ("drawings", "images"):
            (self.folder / name).mkdir(parents=True, exist_ok=True)
        self._bring_back(used)  # before the notes file names them again
        # Strokes and notes first: they cannot be made again. The pictures can (see unpainted).
        for files, strokes, _ in pictures:
            write_safely(self.folder / files["strokes"], json.dumps(strokes).encode("utf-8"))
        if self.file.exists():
            write_safely(self.folder / "previous.json", self.file.read_bytes())
        write_safely(self.file, data)
        for files, strokes, plain in pictures:
            save_png(plain, self.folder / files["plain"])
            save_png(painted_over(plain, strokes), self.folder / files["painted"])
        write_safely(self.folder / "notes.md", markdown)
        with self._images_change:
            attached_since = {image["file"] for note in list(self.notes) for image in list(note.images)}
            self._move_unused(used | attached_since)

    def _bring_back(self, used):
        """Files of a deleted thing come back when the user takes the deletion back."""
        for name in used:
            kept = self.folder / "removed" / Path(name).name
            if not (self.folder / name).exists() and kept.exists():
                os.replace(kept, self.folder / name)

    def _move_unused(self, used):
        """Files of deleted things go to removed/."""
        removed = self.folder / "removed"
        for kind in ("drawings", "images"):
            for path in (self.folder / kind).iterdir():
                if f"{kind}/{path.name}" not in used:
                    removed.mkdir(exist_ok=True)
                    os.replace(path, removed / path.name)

    def wait_until_written(self):
        written = threading.Event()
        self._writer.submit(written.set)
        written.wait()

    def _content(self):
        notes = []
        for note in self.in_order():
            notes.append({
                "id": note.id,
                "kind": "moment" if note.end is None else "from-to",
                "start_frame": note.start,
                "end_frame": note.end,
                "start_time": self._seconds(note.start),
                "end_time": None if note.end is None else self._seconds(note.end),
                "tag": note.tag,
                "text": note.text,
                "drawings": [{"frame": frame, "time": self._seconds(frame), **drawing_files(note.id, frame)}
                             for frame in sorted(note.drawings)],
                "images": note.images,
            })
        return {"format": FORMAT, "version": VERSION,
                "files_folder": self.folder.name,  # the paths of drawings and images start there
                "frame_numbers": "counted from 0; end_frame still belongs to the note",
                "video": self.info, "saved_at": f"{datetime.now():%Y-%m-%d %H:%M:%S}",
                "next_note_id": self.next_id, "notes": notes}

    def _seconds(self, frame):
        return round(self.times[min(frame, len(self.times) - 1)], 4)

    def _markdown(self, content):
        video, notes = content["video"], content["notes"]
        rate = f"{video['fps']} fps" + (" on average (variable frame rate)" if video["variable_frame_rate"] else "")
        lines = [
            f"# Notes on {video['file']}", "",
            f"- Video: `{video['path']}`",
            f"- {video['width']}x{video['height']}, {rate}, {video['frame_count']} frames "
            f"(0 to {video['frame_count'] - 1}), {time_text(video['duration'])} long",
            "- Frames are counted from 0. The last frame of a from-to note belongs to it.",
            f"- {len(notes)} notes: {sum(n['tag'] == WORKED for n in notes)} worked, "
            f"{sum(n['tag'] == PROBLEM for n in notes)} problem, {sum(n['tag'] is None for n in notes)} without a tag",
        ]
        for note in notes:
            when, frames = time_text(note["start_time"]), f"frame {note['start_frame']}"
            if note["kind"] == "from-to":
                when += f" to {time_text(note['end_time'])}"
                frames = f"frames {note['start_frame']} to {note['end_frame']}"
            tag = f" - {note['tag'].upper()}" if note["tag"] else ""
            lines += ["", f"## {when} ({frames}){tag}", "", f"Note {note['id']}", "",
                      note["text"].strip() or "(no text)"]
            pictures = [f"- Drawing on frame {d['frame']} ({time_text(d['time'])}): "
                        f"[painted]({d['painted']}), [plain]({d['plain']})" for d in note["drawings"]]
            pictures += [f"- Attached image: [{i['original_name']}]({i['file']})" for i in note["images"]]
            if pictures:
                lines += ["", *pictures]
        return "\n".join(lines) + "\n"

    def close(self):
        self._writer.shutdown(wait=True)
