"""Video Review Tool: watch a film, write notes at exact frames, paint over frames, attach images.

Start:  VideoReview.exe [video or notes file]      (or: python app.py [video or notes file])
"""
import hashlib
import sys
import tempfile
import traceback
from bisect import bisect_right
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QEvent, QLockFile, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QImage, QImageReader, QPainter, QPalette, QPixmap
from PySide6.QtWidgets import (QAbstractSpinBox, QApplication, QButtonGroup, QFileDialog, QGridLayout, QHBoxLayout,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMessageBox,
                               QPlainTextEdit, QPushButton, QSlider, QSpinBox, QSplitter, QVBoxLayout, QWidget)

from canvas import ERASER, PEN, Canvas
from player import Player
from review import (PROBLEM, WORKED, Review, ReviewError, drawing_files, is_blank, notes_file_for, own_notes_file,
                    painted_over, parse_time, time_text, video_of)
from timeline import TAG_COLORS, Timeline, View
from video import VideoError

APP_NAME = "Video Review Tool"
BIG_STEP = 10
SAVE_AFTER_MS = 400
SAVE_AGAIN_MS = 2000
PEN_COLORS = ["#ff2d2d", "#ffd21f", "#2bd45a", "#2d9bff", "#ffffff", "#000000"]
THUMB = QSize(112, 64)
READABLE_IMAGES = {"." + bytes(name).decode() for name in QImageReader.supportedImageFormats()}
IMAGE_ENDINGS = READABLE_IMAGES | {".avif", ".heic", ".heif", ".jxl", ".psd"}  # the others get a clear message
QImageReader.setAllocationLimit(2048)  # MB; big panoramas are more than Qt's limit of 256
TAG_NAMES = {None: "No tag", WORKED: "Worked", PROBLEM: "Problem"}


def button(text, on_click, tip=None, checkable=False):
    made = QPushButton(text, checkable=checkable, focusPolicy=Qt.FocusPolicy.NoFocus)
    made.clicked.connect(lambda _checked: on_click())
    if tip:
        made.setToolTip(tip)
    return made


def image_files(mime):
    return [url.toLocalFile() for url in mime.urls() if Path(url.toLocalFile()).suffix.lower() in IMAGE_ENDINGS]


class NoteText(QPlainTextEdit):
    """The text field; an image pasted here becomes an attachment."""
    image_pasted = Signal(object)

    def canInsertFromMimeData(self, mime):
        return mime.hasImage() or mime.hasUrls() or super().canInsertFromMimeData(mime)

    def insertFromMimeData(self, mime):
        if image_files(mime) or (mime.hasImage() and not mime.hasFormat("text/plain")):
            self.image_pasted.emit(mime)
        else:
            self.insertPlainText(mime.text())


class FrameBox(QSpinBox):
    def wheelEvent(self, event):
        event.ignore()  # rolling over the field must not change a note


class Window(QMainWindow):
    _written = Signal(object, list)  # error text or None, the drawings of that save; from the writer thread

    def __init__(self):
        super().__init__()
        self.player = None
        self.review = None
        self.selected = None  # the note in the editor
        self.mark = None  # frame of a marked start without an end
        self._locks = []  # [video, notes file]: keep a second window away from them
        self._file_state = None  # size and time of the video file when it was opened
        self._undo = []  # (kind, ...), newest last; see undo()
        self._changed_drawings = {}  # (note id, frame) -> (note, frame, plain picture), not saved yet
        self._thumbs = {}  # file name in the notes' folder -> QIcon
        self._unsaved = False  # something changed since the last save was given to the writer
        self._save_error = None
        self._saved_at = None  # when the notes on the disk were saved, as text; None when there are none
        self._resume_after_scrub = False

        self._save_timer = QTimer(self, singleShot=True, interval=SAVE_AFTER_MS)
        self._save_timer.timeout.connect(self.save_now)
        # After a failed save: no event tells when another program lets go of the file, so try again.
        self._retry_timer = QTimer(self, singleShot=True, interval=SAVE_AGAIN_MS)
        self._retry_timer.timeout.connect(self.save_now)
        self._written.connect(self._show_save_result)

        self._build()
        self.setAcceptDrops(True)
        self.resize(1500, 900)
        self._show_film()
        self.winId()  # makes the window's handle exist now
        self.windowHandle().installEventFilter(self)

    # ==== building the window

    def _build(self):
        self.canvas = Canvas()
        self.canvas.stroke_started.connect(self._prepare_painting)
        self.canvas.stroke_finished.connect(self._add_stroke)
        self.timeline = Timeline()
        self.timeline.scrub_started.connect(self._start_scrub)
        self.timeline.scrubbed.connect(lambda frame: self.go(frame))
        self.timeline.scrub_ended.connect(self._end_scrub)
        self.timeline.note_clicked.connect(lambda note: self.select_and_go(note, View.KEEP))
        self.timeline.note_grabbed.connect(self._grab_note)
        self.timeline.note_dragged.connect(self._drag_note)
        self.timeline.note_drag_ended.connect(self._end_note_drag)

        left = QWidget()
        column = QVBoxLayout(left, spacing=6)
        column.setContentsMargins(8, 8, 4, 8)
        column.addLayout(self._build_file_bar())
        column.addLayout(self._build_paint_bar())
        column.addWidget(self.canvas, 1)
        column.addLayout(self._build_transport())
        column.addWidget(self.timeline)

        splitter = QSplitter()
        splitter.addWidget(left)
        splitter.addWidget(self._build_notes())
        splitter.setStretchFactor(0, 1)
        splitter.setSizes([1090, 410])
        self.setCentralWidget(splitter)

    def _build_file_bar(self):
        row = QHBoxLayout(spacing=4)
        self.save_button = button("Save", self.save, "Save the notes now (Ctrl+S). They are also saved by themselves")
        self.save_as_button = button("Save as...", self.save_as, "Go on in another notes file (Ctrl+Shift+S)")
        self.saved = QLabel(objectName="saved")
        self.saved.setMinimumWidth(1)  # a long file name is cut off and does not widen the window
        row.addWidget(button("Open video...", self.choose_video,
                             "Ctrl+O, or drop a video or a notes file on the window"))
        row.addWidget(self.save_button)
        row.addWidget(self.save_as_button)
        row.addSpacing(8)
        row.addWidget(self.saved, 1)
        return row

    def _build_paint_bar(self):
        row = QHBoxLayout(spacing=4)
        self.pen_button = button("Pen", lambda: self.toggle_tool(PEN), "Paint over this frame (P)", True)
        self.eraser_button = button("Eraser", lambda: self.toggle_tool(ERASER), "Rub out paint (E)", True)
        self.color_buttons = QButtonGroup(self)
        row.addWidget(self.pen_button)
        for color in PEN_COLORS:
            one = button("", lambda c=color: self.choose_color(c), "Pen colour", True)
            one.setFixedSize(26, 26)
            one.setStyleSheet(f"QPushButton{{background:{color};border:2px solid #15171b;border-radius:13px}}"
                              "QPushButton:checked{border:3px solid #4da3ff}")
            one.setChecked(color == self.canvas.color)
            self.color_buttons.addButton(one)
            row.addWidget(one)
        row.addSpacing(8)
        row.addWidget(QLabel("Thickness"))
        self.thickness = QSlider(Qt.Orientation.Horizontal, minimum=1, maximum=40, value=self.canvas.thickness,
                                 focusPolicy=Qt.FocusPolicy.NoFocus)
        self.thickness.setFixedWidth(120)
        self.thickness.valueChanged.connect(lambda value: setattr(self.canvas, "thickness", value))
        row.addWidget(self.thickness)
        row.addWidget(self.eraser_button)
        self.undo_button = button("Undo", self.undo, "Take back the last paint stroke, moved note or deletion (Ctrl+Z)")
        self.clear_button = button("Clear", self.clear_drawing, "Remove all paint from this frame")
        row.addWidget(self.undo_button)
        row.addWidget(self.clear_button)
        row.addStretch(1)
        return row

    def _build_transport(self):
        row = QHBoxLayout(spacing=4)
        self.play_button = button("Play", self.toggle_play, "Space")
        self.play_button.setFixedWidth(76)
        self.position = QLabel(objectName="position", textInteractionFlags=Qt.TextInteractionFlag.NoTextInteraction)
        self.mark_label = QLabel(objectName="mark")
        self.transport = [
            button(f"-{BIG_STEP}", lambda: self.step(-BIG_STEP), f"{BIG_STEP} frames back (Shift+Left)"),
            button("< Frame", lambda: self.step(-1), "One frame back (Left)"),
            self.play_button,
            button("Frame >", lambda: self.step(1), "One frame forward (Right)"),
            button(f"+{BIG_STEP}", lambda: self.step(BIG_STEP), f"{BIG_STEP} frames forward (Shift+Right)"),
        ]
        self.note_button = button("Note here", self.note_here, "New note at this frame (N)")
        self.start_button = button("Mark start", self.mark_start, "Start of a from-to note (I)")
        self.end_button = button("Mark end", self.mark_end, "End of the from-to note (O)")
        for one in self.transport:
            row.addWidget(one)
        row.addSpacing(12)
        row.addWidget(self.position)
        row.addStretch(1)
        row.addWidget(self.mark_label)
        for one in (self.note_button, self.start_button, self.end_button):
            row.addWidget(one)
        return row

    def _build_notes(self):
        self.note_list = QListWidget(focusPolicy=Qt.FocusPolicy.NoFocus, wordWrap=True)
        self.note_list.itemClicked.connect(lambda item: self.select_and_go(item.data(Qt.ItemDataRole.UserRole)))

        self.editor = QWidget()
        column = QVBoxLayout(self.editor, spacing=6)
        column.setContentsMargins(0, 0, 0, 0)
        grid = QGridLayout(horizontalSpacing=6, verticalSpacing=4)
        grid.setColumnStretch(1, 1)
        self.start_label, self.start_time, self.start_frame = self._build_time_row(grid, 0, self.set_start)
        self.end_label, self.end_time, self.end_frame = self._build_time_row(grid, 1, self.set_end)
        self.no_end_button = button("Remove end", lambda: self.set_end(None), "Make it a note at one moment")
        grid.addWidget(self.no_end_button, 1, 4)
        column.addLayout(grid)

        tags = QHBoxLayout(spacing=4)
        self.tag_buttons = {}
        group = QButtonGroup(self)
        for tag, name in TAG_NAMES.items():
            one = button(name, lambda t=tag: self.set_tag(t), checkable=True)
            one.setStyleSheet(f"QPushButton:checked{{background:{TAG_COLORS[tag].name()};color:#101114;"
                              "font-weight:bold}")
            group.addButton(one)
            self.tag_buttons[tag] = one
            tags.addWidget(one, 1)
        column.addLayout(tags)

        self.text = NoteText(placeholderText="Write here. Esc goes back to the film.", tabChangesFocus=True)
        self.text.setAcceptDrops(False)  # the window takes dropped files
        self.text.textChanged.connect(self._text_edited)
        self.text.image_pasted.connect(self.attach_from)
        column.addWidget(self.text, 1)

        self.pictures = QListWidget(focusPolicy=Qt.FocusPolicy.NoFocus, viewMode=QListWidget.ViewMode.IconMode,
                                    iconSize=THUMB, movement=QListWidget.Movement.Static, spacing=4,
                                    resizeMode=QListWidget.ResizeMode.Adjust)
        self.pictures.setFixedHeight(200)
        self.pictures.itemClicked.connect(self._picture_clicked)
        self.pictures.itemSelectionChanged.connect(
            lambda: self.remove_button.setEnabled(bool(self.pictures.selectedItems())))
        column.addWidget(self.pictures)
        row = QHBoxLayout(spacing=4)
        row.addWidget(button("Attach image...", self.choose_images, "Or drop it on the window, or Ctrl+V"))
        self.remove_button = button("Remove picture", self.remove_picture, "Remove the chosen drawing or image")
        self.remove_button.setEnabled(False)
        row.addWidget(self.remove_button)
        row.addStretch(1)
        row.addWidget(button("Delete note", self.delete_note, "Del; Ctrl+Z brings it back"))
        column.addLayout(row)

        self.status = QLabel(wordWrap=True, objectName="status")
        self.copy_button = button("Copy path for AI", self.copy_path,
                                  "Copies the path of notes.md, to paste into the chat with your AI")

        notes = QWidget(minimumWidth=410)  # wide enough for the editor, so that the picture does not jump
        column = QVBoxLayout(notes, spacing=8)
        column.setContentsMargins(4, 8, 8, 8)
        column.addWidget(self.note_list, 2)
        column.addWidget(self.editor, 3)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self.copy_button)
        column.addWidget(self.status)
        column.addLayout(row)
        return notes

    def _build_time_row(self, grid, row, on_frame):
        label = QLabel()
        time = QLineEdit(toolTip="Time, for example 1:42.5")
        time.setFixedWidth(100)
        frame = FrameBox(buttonSymbols=QAbstractSpinBox.ButtonSymbols.NoButtons, prefix="frame ",
                         keyboardTracking=False)
        time.returnPressed.connect(self.setFocus)
        frame.lineEdit().returnPressed.connect(self.setFocus)
        time.editingFinished.connect(lambda: self._time_typed(time, on_frame))
        frame.editingFinished.connect(lambda: self._frame_typed(frame, on_frame))
        grid.addWidget(label, row, 0)
        grid.addWidget(time, row, 1)
        grid.addWidget(frame, row, 2)
        grid.addWidget(button("= shown frame", lambda: on_frame(self.player.target), "Use the frame on the screen"),
                       row, 3)
        return label, time, frame

    # ==== opening and closing a film

    def choose_video(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open a video or a notes file")
        if path:
            self.open_file(path)

    def open_file(self, path):
        """A video, or a notes file (.json), which opens its video."""
        path = Path(path).resolve()
        try:
            if path.suffix.lower() != ".json":
                self.open_video(path, notes_file_for(path))
            elif path.name == "review.json" and path.parent.name.endswith("_review"):
                # from an old <video>_review folder: its notes are taken over
                video = video_of(path).resolve()
                self.open_video(video, notes_file_for(video))
            else:
                self.open_video(video_of(path).resolve(), path)
        except (ReviewError, OSError) as error:
            QMessageBox.warning(self, APP_NAME, f"{path.name}\n\n{error}")

    def open_video(self, path, notes_file):
        """The film that is open stays open when another one cannot be opened."""
        if self.player:
            same_film, same_notes = path == self.review.video, notes_file == self.review.file
            if same_film and same_notes and file_state(path) == self._file_state:
                return
            if not same_film and not same_notes:
                self._save_everything()
            elif not self.close_film():  # its locks are needed for the new one
                return
        lock = lock_for(path)
        if not lock:
            QMessageBox.information(self, APP_NAME, f"{path.name} is already open in another window.")
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        player, problem, notes_lock = None, None, None
        try:
            state = file_state(path)
            player = Player(path)
            review = self._load_review(path, notes_file, player)
            notes_lock = lock_for(review.file)
            if not notes_lock and not review.notes:  # film.mp4 and film.mov, both without notes until now
                review.file = own_notes_file(path)
                notes_lock = lock_for(review.file)
            if not notes_lock:
                raise ReviewError("Its notes file is in use by another window.")
            repair_error = self._repair(review, player.reader)
        except (VideoError, ReviewError, OSError) as error:
            problem = error
        finally:
            QApplication.restoreOverrideCursor()
        if problem:
            QMessageBox.warning(self, APP_NAME, f"{path.name}\n\n{problem}")
        if problem or not self.close_film():
            if player:
                player.close()
            for one in (lock, notes_lock):
                if one:
                    one.unlock()
            return
        self.player, self.review, self._locks, self._file_state = player, review, [lock, notes_lock], state
        self._saved_at = review.saved_at
        self.player.picture.connect(self._show_picture)
        self.player.playing_changed.connect(self._show_playing)
        self.player.failed.connect(self.say)
        self._show_film()
        self.go(0)
        if repair_error:
            self.say(f"The notes could not be brought up to date: {repair_error}", bad=True)
        elif review.taken_over_from:
            self.say(f"The notes were copied from {review.taken_over_from.name}. That old folder is not used any more.")
        for warning in review.warnings:
            QMessageBox.warning(self, APP_NAME, warning)
        if review.notes and review.video_changed:
            self._ask_about_changed_video()

    def _load_review(self, path, notes_file, player):
        reader = player.reader
        return Review(path, notes_file, {
            "width": reader.width, "height": reader.height, "fps": round(reader.fps, 3),
            "variable_frame_rate": reader.variable_rate, "frame_count": reader.frame_count,
            "duration": round(reader.duration, 4)}, player.times)

    def _repair(self, review, reader):
        """Finish a save that was cut off when the PC or the app went down. Gives the error text or None."""
        if review.video_changed:
            return None
        unpainted, errors = review.unpainted(), []
        if unpainted or review.markdown_is_old():
            pictures = [(note, frame, reader.image(frame)[1]) for note, frame in unpainted]
            review.save(pictures, lambda error, _drawings: errors.append(error))
            review.wait_until_written()
        return errors[0] if errors else None

    def _ask_about_changed_video(self):
        box = QMessageBox(QMessageBox.Icon.Question, APP_NAME,
                          "This video file is not the same as when you wrote the notes "
                          f"(it had {self.review.reviewed_video['frame_count']} frames, now "
                          f"{self.review.info['frame_count']}). Old notes may point at the wrong frames.", parent=self)
        box.addButton("Keep the notes", QMessageBox.ButtonRole.AcceptRole)
        new = box.addButton("Start new notes", QMessageBox.ButtonRole.DestructiveRole)
        box.setInformativeText("The old notes are then kept under another name.")
        box.exec()
        if box.clickedButton() is new:
            try:
                self.review.set_aside()
            except OSError as error:
                self.say(f"The old notes could not be renamed: {error}", bad=True)
                return
            self._select(None)
            self._save_soon()  # an empty notes file, so that an old folder is not taken over again

    def close_film(self):
        """Save and let go of the film. False when the user wants to stay because saving failed."""
        if not self.player:
            return True
        self._save_everything()
        if self._save_error:
            answer = QMessageBox.warning(
                self, APP_NAME, f"The notes could not be saved:\n{self._save_error}\n\nClose anyway?",
                QMessageBox.StandardButton.Close | QMessageBox.StandardButton.Cancel)
            if answer != QMessageBox.StandardButton.Close:
                return False
        self.player.close()
        self.review.close()
        for lock in self._locks:
            lock.unlock()
        self._locks = []
        self.player = self.review = self._file_state = self.selected = self.mark = self._save_error = None
        self._saved_at = None
        self._undo, self._changed_drawings, self._thumbs, self._unsaved = [], {}, {}, False
        self._show_film()
        return True

    def _save_everything(self):
        if self.timeline.dragging:
            self.timeline.cancel_drag()
        self.canvas.finish_stroke()
        self.setFocus()  # a time that is still being typed counts
        self.save_now()
        self.review.wait_until_written()
        QApplication.sendPostedEvents(self, QEvent.Type.MetaCall)  # the result of that writing

    def closeEvent(self, event):
        event.setAccepted(self.close_film())

    def _show_film(self):
        """Fit the whole window to the open film, or to none."""
        film = self.player is not None
        self.setWindowTitle(f"{self.review.video.name} - {APP_NAME}" if film else APP_NAME)
        self.canvas.set_film(self.player.reader.pixel_aspect if film else 1.0)
        self.timeline.set_film(self.player.times if film else [])
        self.position.setText("")
        self._show_save_state()
        self.set_tool(None)
        for one in [self.save_button, self.save_as_button, *self.transport, self.note_button, self.start_button,
                    self.pen_button, self.eraser_button, self.copy_button, self.thickness,
                    *self.color_buttons.buttons()]:
            one.setEnabled(film)
        if film:
            for box in (self.start_frame, self.end_frame):
                box.setRange(0, self.player.last)
        self.say("")
        self._select(None)

    # ==== moving in the film

    def go(self, frame, view=View.REVEAL):
        self.player.go(frame)
        self.canvas.can_paint = self.canvas.frame == self.player.target
        self.timeline.set_playhead(self.player.target, view)

    def step(self, count):
        self.go(self.player.target + count)

    def toggle_play(self):
        self.canvas.finish_stroke()
        if self.player.playing:
            self.player.pause()
        else:
            self.player.play()
            self.timeline.set_playhead(self.player.target, View.REVEAL)

    def _show_playing(self, playing):
        self.play_button.setText("Pause" if playing else "Play")
        self._show_strokes()

    def _start_scrub(self):
        self.setFocus()
        self._resume_after_scrub = self.player.playing

    def _end_scrub(self):
        if self._resume_after_scrub:
            self._resume_after_scrub = False
            if self.player.target < self.player.last:  # play on the last frame would start from the beginning
                self.player.play()

    def _show_picture(self, frame, image):
        """The one place where a picture gets on the screen, always together with its number."""
        self.canvas.set_picture(frame, image, [] if self.player.playing else self._strokes_at(frame))
        self.canvas.can_paint = frame == self.player.target
        self.position.setText(f"{time_text(self.player.times[frame])}   frame {frame}"
                              f"<span style='color:#8a94a6;font-size:13px'> of 0-{self.player.last}</span>")
        self.timeline.set_playhead(self.player.target, View.FOLLOW if self.player.playing else View.KEEP)
        self._show_undo_buttons()

    # ==== notes

    def note_here(self):
        self.player.pause()
        self._open_new(self.review.add_note(self.player.target))

    def mark_start(self):
        self.mark = self.player.target
        self._show_notes()

    def mark_end(self):
        if self.mark is None:
            return
        self.player.pause()
        start, self.mark = self.mark, None
        self._open_new(self.review.add_note(start, self.player.target))

    def drop_mark(self):
        self.mark = None
        self._show_notes()

    def _open_new(self, note):
        self._select(note)
        self.text.setFocus()
        self._save_soon()

    def select_and_go(self, note, view=View.REVEAL):
        self.setFocus()
        self._select(note)
        self.go(note.start, view)

    def _grab_note(self):
        self.setFocus()  # a time that is still being typed counts first
        self.player.pause()  # else the timeline turns its page under the mouse

    def _drag_note(self, note, start, end, shown):
        """While the mouse moves or resizes the note on the timeline: its frame there is on the screen."""
        note.start, note.end = start, end
        self._show_times()
        self._show_notes()
        self.go(shown, View.KEEP)  # the timeline scrolls by itself during a drag

    def _end_note_drag(self, note, start, end):
        moved = (note.start, note.end) != (start, end)
        if moved:
            self._undo.append(("times", note, start, end))
        if moved or self._unsaved:  # save_now waited for the end of the drag
            self._save_soon()

    def _select(self, note):
        is_other = note is not self.selected
        if is_other:
            self.setFocus()  # a time that is still being typed belongs to the note before
        self.selected = note
        self.editor.setVisible(note is not None)
        if note:
            if is_other:
                self.text.blockSignals(True)
                self.text.setPlainText(note.text)
                self.text.blockSignals(False)
            self.tag_buttons[note.tag].setChecked(True)
        self._show_times()
        self._show_notes()
        self._show_pictures()
        self._show_strokes()

    def set_start(self, frame):
        end = self.selected.end
        self._set_times(frame, end if end is None else max(frame, end))

    def set_end(self, frame):
        start = self.selected.start
        self._set_times(start if frame is None else min(start, frame), frame)

    def _set_times(self, start, end):
        note = self.selected
        if (start, end) != (note.start, note.end):
            self._undo.append(("times", note, note.start, note.end))
            note.start, note.end = start, end
            self._save_soon()
        self._show_times()
        self._show_notes()
        self._show_strokes()  # the shown frame may belong to this note now, or not any more

    def _time_typed(self, field, on_frame):
        if not field.isModified():
            return
        seconds = parse_time(field.text())
        if seconds is None:
            self.say("Write a time like 1:42 or 1:42.5")
            self._show_times()
        else:  # the frame on the screen at that time; 0.6 ms because the shown times are rounded
            on_frame(max(0, bisect_right(self.player.times, seconds + 0.0006) - 1))

    def _frame_typed(self, box, on_frame):
        shown = self.selected.start if box is self.start_frame else self.selected.end
        if box.value() != shown and not (shown is None and box.value() == box.minimum()):
            on_frame(box.value())

    def set_tag(self, tag):
        self.selected.tag = tag
        self._show_notes()
        self._save_soon()

    def _text_edited(self):
        self.selected.text = self.text.toPlainText()
        self._show_notes()
        self._save_soon()

    def delete_note(self):
        if not self.selected:
            return
        note = self.selected
        self.review.notes.remove(note)
        self._undo.append(("note", note))
        self.setFocus()
        self._select(None)
        self._save_soon()
        self.say("Note deleted. Undo (Ctrl+Z) brings it back.")

    # ==== painting

    def toggle_tool(self, tool):
        self.set_tool(None if self.canvas.tool == tool else tool)

    def set_tool(self, tool):
        self.canvas.set_tool(tool)
        self.pen_button.setChecked(tool == PEN)
        self.eraser_button.setChecked(tool == ERASER)

    def choose_color(self, color):
        self.canvas.color = color
        self.set_tool(PEN)

    def _note_painted_on(self, frame):
        """The note whose paint is shown on this frame and gets new paint. The chosen note if the frame belongs to
        it, also when it has no paint there yet; else a note that has a drawing there."""
        if self.selected and (self.selected.covers(frame) or frame in self.selected.drawings):
            return self.selected
        return next((note for note in self.review.in_order() if frame in note.drawings), None)

    def _strokes_at(self, frame):
        note = self._note_painted_on(frame)
        return note.drawings.get(frame, []) if note else []

    def _show_strokes(self):
        """Paint is hidden while playing: for one frame it would look like a fault in the film."""
        if self.canvas.image is not None:
            self.canvas.set_strokes([] if self.player.playing else self._strokes_at(self.canvas.frame))
        self._show_undo_buttons()

    def _show_undo_buttons(self):
        self.undo_button.setEnabled(bool(self._undo))
        self.clear_button.setEnabled(self.canvas.image is not None and bool(self._strokes_at(self.canvas.frame)))

    def _prepare_painting(self):
        self.setFocus()
        self.player.pause()

    def _add_stroke(self, frame, stroke):
        note, is_new = self._note_painted_on(frame), False
        before = self._strokes_at(frame)
        strokes = [*before, stroke]
        if is_blank(self.canvas.image.size(), strokes):
            strokes = []
        if not before and not strokes:
            return  # a click beside the picture, or the eraser where nothing is painted
        if note is None:
            note, is_new = self.review.add_note(frame), True
        self._undo.append(("strokes", note, frame, before, is_new))
        self._set_strokes(note, frame, strokes)
        if note is not self.selected:
            self._select(note)

    def clear_drawing(self):
        self.player.pause()
        frame = self.canvas.frame
        self._remove_drawing(self._note_painted_on(frame), frame)

    def _remove_drawing(self, note, frame):
        self._undo.append(("strokes", note, frame, note.drawings[frame], False))
        self._set_strokes(note, frame, [])

    def _set_strokes(self, note, frame, strokes):
        """Called with this frame on the screen, except when a whole drawing is removed."""
        if strokes:
            note.drawings[frame] = strokes
            plain = self.canvas.image
            self._changed_drawings[note.id, frame] = (note, frame, plain)
            self._thumbs[drawing_files(note.id, frame)["painted"]] = thumb(painted_over(plain, strokes))
        else:
            note.drawings.pop(frame, None)
            self._changed_drawings.pop((note.id, frame), None)
        self._show_strokes()
        self._show_pictures()
        self._show_notes()
        self._save_soon()

    def undo(self):
        """Takes back the last paint stroke, change of a note's times, deleted note or removed picture."""
        self.canvas.finish_stroke()
        if not self._undo:
            return
        kind, note, *rest = self._undo[-1]
        if kind == "strokes" and self.canvas.frame != rest[0]:
            self.go(rest[0])  # show where it happens first; the next Undo takes it back
            self.say("The last paint was on this frame. Press Undo again to take it back.")
            return
        self._undo.pop()
        if kind == "note":
            self.review.notes.append(note)
        elif kind == "image":
            note.images.insert(*rest)
        elif kind == "times":
            only_end_changed = note.start == rest[0]
            note.start, note.end = rest
            self.go(note.last if only_end_changed else note.start)  # the edge that changes back
        else:
            frame, before, is_new = rest
            self._set_strokes(note, frame, before)
            if is_new and not (note.drawings or note.images or note.text or note.tag):
                self.review.notes.remove(note)
                self._select(None)
                self._save_soon()
                return
        self._select(note)
        self._save_soon()

    # ==== attached images

    def choose_images(self):
        endings = " ".join(f"*{ending}" for ending in sorted(READABLE_IMAGES))
        paths, _ = QFileDialog.getOpenFileNames(self, "Attach images", filter=f"Images ({endings})")
        self.attach([(path, Path(path).name) for path in paths])

    def attach_from(self, mime):
        """From the clipboard or a drop. False when there is no image in it."""
        files = image_files(mime)
        if files:
            self.attach([(path, Path(path).name) for path in files])
        elif mime.hasImage():
            self.attach([(QImage(mime.imageData()), "pasted image")])
        return bool(files) or mime.hasImage()

    def attach(self, sources):
        good = []
        for source, name in sources:
            image = source if isinstance(source, QImage) else QImageReader(source).read()
            if image.isNull():
                self.say(f"{name} is not a readable image. Save it as PNG or JPG first.", bad=True)
            else:
                good.append((source, name, image))
        if not good:
            return
        self.player.pause()
        note = self.selected or self.review.add_note(self.player.target)
        for source, name, image in good:
            try:
                attached = self.review.attach(note, source, name)
            except OSError as error:
                self.say(f"{name} could not be copied: {error}", bad=True)
                break
            self._thumbs[attached["file"]] = thumb(image)
        self._select(note)
        self._save_soon()

    def _show_pictures(self):
        self.pictures.clear()
        if not self.selected:
            return
        for frame in sorted(self.selected.drawings):
            self._add_picture(drawing_files(self.selected.id, frame)["painted"], f"frame {frame}", ("drawing", frame))
        for image in self.selected.images:
            self._add_picture(image["file"], image["original_name"], ("image", image))

    def _add_picture(self, file, caption, what):
        if file not in self._thumbs:
            self._thumbs[file] = thumb(QImage(str(self.review.folder / file)))
        item = QListWidgetItem(self._thumbs[file], caption, self.pictures)
        item.setSizeHint(QSize(THUMB.width() + 6, THUMB.height() + 24))
        item.setData(Qt.ItemDataRole.UserRole, what)
        item.setToolTip(caption)

    def _picture_clicked(self, item):
        kind, what = item.data(Qt.ItemDataRole.UserRole)
        if kind == "drawing":
            self.setFocus()
            self.go(what)

    def remove_picture(self):
        kind, what = self.pictures.selectedItems()[0].data(Qt.ItemDataRole.UserRole)
        note = self.selected
        if kind == "drawing":
            self._remove_drawing(note, what)
        else:
            place = next(n for n, image in enumerate(note.images) if image["file"] == what["file"])
            self._undo.append(("image", note, place, note.images.pop(place)))
            self._select(note)
            self._save_soon()
        self.say("Picture removed. Undo (Ctrl+Z) brings it back.")

    # ==== showing notes

    def _show_times(self):
        note = self.selected
        if not note:
            return
        ranged = note.end is not None
        self.start_label.setText("From" if ranged else "At")
        self.end_label.setText("To")
        self.no_end_button.setEnabled(ranged)
        for field, box, frame in ((self.start_time, self.start_frame, note.start),
                                  (self.end_time, self.end_frame, note.end)):
            field.setText("" if frame is None else time_text(self.player.times[min(frame, self.player.last)]))
            box.setSpecialValueText("no end" if frame is None else "")
            box.setValue(frame or 0)

    def _show_notes(self):
        notes = self.review.in_order() if self.review else []
        self.note_list.clear()
        for note in notes:
            when = time_text(self.player.times[min(note.start, self.player.last)])
            frames = f"frame {note.start}"
            if note.end is not None:
                when += f" - {time_text(self.player.times[min(note.end, self.player.last)])}"
                frames = f"frames {note.start}-{note.end}"
            tag = f"   {TAG_NAMES[note.tag]}" if note.tag else ""
            extras = [f"{len(note.drawings)} painted"] * bool(note.drawings) + [f"{len(note.images)} attached"] * bool(
                note.images)
            first_line = note.text.strip().split("\n")[0][:120] or "(no text yet)"
            item = QListWidgetItem(f"{when}   {frames}{tag}\n{first_line}"
                                   + (f"\n{', '.join(extras)}" if extras else ""), self.note_list)
            item.setIcon(tag_icon(note.tag))
            item.setData(Qt.ItemDataRole.UserRole, note)
            if note is self.selected:
                item.setSelected(True)
                self.note_list.scrollToItem(item)
        self.timeline.set_notes(notes, self.selected, self.mark)
        self.mark_label.setText("" if self.mark is None else f"Start marked at frame {self.mark}")
        self.end_button.setEnabled(self.mark is not None)

    def say(self, text, bad=False):
        self.status.setStyleSheet("color:#ff7b72;font-weight:bold" if bad else "")
        self.status.setText(text)

    # ==== saving

    def save(self):
        """The user asks for it: written at once, also when nothing changed."""
        self._finish_input()
        self._unsaved = True
        self._show_save_state()  # "Saving..." until the writer answers
        self.save_now()

    def save_as(self):
        path, _ = QFileDialog.getSaveFileName(self, "Save the notes as", str(self.review.file), "Notes (*.json)")
        if path:
            self.save_to(path)

    def save_to(self, path):
        """Go on in this notes file. The one until now stays as it is."""
        path = Path(path).resolve()
        if path.suffix.lower() != ".json":
            path = path.with_name(path.name + ".json")
        if path == self.review.file:
            self.save()
            return
        lock = lock_for(path)
        if not lock:
            self.say(f"{path.name} is open in another window.", bad=True)
            return
        self._save_everything()
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            aside = self.review.move_to(path)
        except OSError as error:
            lock.unlock()
            self.say(f"Not saved as {path.name}: {error}", bad=True)
            return
        finally:
            QApplication.restoreOverrideCursor()
        self._locks[1].unlock()
        self._locks[1] = lock
        self.save()
        self.say(f"These notes are now in {path}. Open that file to go on with them another time."
                 + (f" The notes that were there are kept as {aside.name}." if aside else ""))

    def _finish_input(self):
        """A stroke that is being painted and a time that is being typed count. The text field keeps the cursor."""
        self.canvas.finish_stroke()
        if isinstance(QApplication.focusWidget(), (QLineEdit, QSpinBox)):
            self.setFocus()

    def _save_soon(self):
        self._show_undo_buttons()
        self._unsaved = True
        self._show_save_state()
        if not self._save_timer.isActive():
            self._save_timer.start()

    def save_now(self):
        self._save_timer.stop()
        self._retry_timer.stop()
        if not self._unsaved or self.timeline.dragging:  # half a drag is never saved, see _end_note_drag
            return
        self._unsaved = False
        drawings, self._changed_drawings = list(self._changed_drawings.values()), {}
        self.review.save(drawings, self._written.emit)

    def _show_save_result(self, error, drawings):
        had_error, self._save_error = self._save_error, error
        if error:
            self._unsaved = True
            for note, frame, plain in drawings:
                if frame in note.drawings:
                    self._changed_drawings.setdefault((note.id, frame), (note, frame, plain))
            self.say(f"The notes could not be saved, trying again: {error}", bad=True)
            self._retry_timer.start()
        else:
            self._saved_at = f"{datetime.now():%H:%M:%S}"
            if had_error:
                self.say("")
        self._show_save_state()

    def _show_save_state(self):
        """The one place that says next to the Save buttons how things stand, and in which file."""
        if not self.review:
            text, color, tip = "", "#9aa3b2", ""
        else:
            if self._save_error:
                state, color = "NOT SAVED", "#ff7b72"
            elif self._unsaved:
                state, color = "Saving...", "#ffc83c"
            elif self._saved_at:
                state, color = f"Saved {self._saved_at}", "#5fd38a"
            else:
                state, color = "No notes yet", "#9aa3b2"
            text, tip = f"{state}   {self.review.file.name}", str(self.review.file)
        self.saved.setText(text)
        self.saved.setStyleSheet(f"color:{color}")
        self.saved.setToolTip(tip)

    def copy_path(self):
        if not self.review.notes and not self.review.file.exists():
            self.say("There are no notes yet.")
            return
        readable = self.review.folder / "notes.md"
        if not readable.exists():  # old notes that were taken over for a film that was rendered again
            self._unsaved = True
        self.save_now()
        self.review.wait_until_written()
        if not readable.exists():
            self.say("The notes could not be saved, so there is nothing to copy.", bad=True)
            return
        path = str(readable)
        QGuiApplication.clipboard().setText(path)
        self.say(f"Copied: {path}")

    # ==== keys and drops

    def eventFilter(self, target, event):
        """All keys in one place. They reach the window first, before any field or button in it."""
        if event.type() == QEvent.Type.KeyPress and not QApplication.activeModalWidget() and self._key(event):
            return True
        return super().eventFilter(target, event)

    def _key(self, event):
        # Letters by their place on the keyboard, so that they work with a Cyrillic layout too.
        native = event.nativeVirtualKey()
        key = Qt.Key(native) if 0x41 <= native <= 0x5A else event.key()
        control = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
        shift = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        if self.timeline.dragging:  # the mouse holds a note: Esc puts it back, nothing else may touch it
            if key == Qt.Key.Key_Escape:
                self.timeline.cancel_drag()
            return True
        if control and key == Qt.Key.Key_O:
            self.choose_video()
            return True
        if not self.player:
            return False
        if control and key == Qt.Key.Key_S:
            self.save_as() if shift else self.save()
            return True
        if isinstance(QApplication.focusWidget(), (QPlainTextEdit, QLineEdit, QSpinBox)):
            if key == Qt.Key.Key_Escape:
                self.setFocus()
                return True
            return False
        if control:
            action = {Qt.Key.Key_Z: self.undo,
                      Qt.Key.Key_V: lambda: self.attach_from(QGuiApplication.clipboard().mimeData())}.get(key)
        else:
            size = BIG_STEP if shift else 1
            action = {Qt.Key.Key_Space: self.toggle_play,
                      Qt.Key.Key_Left: lambda: self.step(-size), Qt.Key.Key_Right: lambda: self.step(size),
                      Qt.Key.Key_Home: lambda: self.go(0), Qt.Key.Key_End: lambda: self.go(self.player.last),
                      Qt.Key.Key_N: self.note_here, Qt.Key.Key_I: self.mark_start, Qt.Key.Key_O: self.mark_end,
                      Qt.Key.Key_P: lambda: self.toggle_tool(PEN), Qt.Key.Key_E: lambda: self.toggle_tool(ERASER),
                      Qt.Key.Key_Delete: self.delete_note, Qt.Key.Key_Escape: self.drop_mark}.get(key)
        if action:
            action()
        return bool(action)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls() or event.mimeData().hasImage():
            event.acceptProposedAction()

    def dropEvent(self, event):
        mime = event.mimeData()
        videos = [url.toLocalFile() for url in mime.urls()
                  if url.isLocalFile() and Path(url.toLocalFile()).suffix.lower() not in IMAGE_ENDINGS]
        event.acceptProposedAction()
        self.activateWindow()
        if videos:
            self.open_file(videos[0])
        elif self.player:
            self.attach_from(mime)
        else:
            self.say("Open a video first, then drop images.")


def lock_for(path):
    """A lock that other windows of this app respect, or None when one of them has it."""
    lock = QLockFile(f"{tempfile.gettempdir()}/video-review-"
                     f"{hashlib.sha1(str(path).lower().encode()).hexdigest()}.lock")
    lock.setStaleLockTime(0)  # a lock is only void when its program is gone
    return lock if lock.tryLock(0) else None


def file_state(path):
    state = path.stat()
    return state.st_size, state.st_mtime_ns


def thumb(image):
    if image.isNull():
        image = QImage(THUMB, QImage.Format.Format_RGB32)
        image.fill(QColor("#552222"))
    return QIcon(QPixmap.fromImage(image.scaled(THUMB, Qt.AspectRatioMode.KeepAspectRatio,
                                                Qt.TransformationMode.SmoothTransformation)))


def tag_icon(tag):
    picture = QPixmap(14, 14)
    picture.fill(Qt.GlobalColor.transparent)
    painter = QPainter(picture)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(TAG_COLORS[tag])
    painter.drawEllipse(1, 1, 12, 12)
    painter.end()
    return QIcon(picture)


def dark(app):
    app.setStyle("Fusion")
    colors = QPalette()
    for role, color in {
            QPalette.ColorRole.Window: "#23262d", QPalette.ColorRole.WindowText: "#e3e6ec",
            QPalette.ColorRole.Base: "#1b1d22", QPalette.ColorRole.AlternateBase: "#23262d",
            QPalette.ColorRole.Text: "#e3e6ec", QPalette.ColorRole.Button: "#343944",
            QPalette.ColorRole.ButtonText: "#e3e6ec", QPalette.ColorRole.Highlight: "#2f5f94",
            QPalette.ColorRole.HighlightedText: "#ffffff", QPalette.ColorRole.PlaceholderText: "#7d8697",
            QPalette.ColorRole.ToolTipBase: "#343944", QPalette.ColorRole.ToolTipText: "#e3e6ec"}.items():
        colors.setColor(role, QColor(color))
    for role in (QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText, QPalette.ColorRole.WindowText):
        colors.setColor(QPalette.ColorGroup.Disabled, role, QColor("#6b7383"))
    app.setPalette(colors)
    app.setStyleSheet("QPushButton{padding:5px 10px} QPushButton:checked{background:#2f5f94}"
                      "#position{font-size:20px;font-weight:bold} #mark{color:#ffc83c} #status{color:#9aa3b2}"
                      "QListWidget::item{padding:4px;border-bottom:1px solid #2c3038}"
                      "QListWidget::item:selected{background:#2f5f94;color:white}")


def show_crash(kind, error, trace):
    """An unexpected error must be seen, not swallowed (there is no console). The notes stay saved."""
    text = "".join(traceback.format_exception(kind, error, trace))
    sys.excepthook = sys.__excepthook__  # one message is enough
    QMessageBox.critical(None, APP_NAME,
                         f"Something went wrong. Please show this to your AI or report it on GitHub:\n\n{text}")
    sys.excepthook = show_crash


def main():
    app = QApplication(sys.argv)
    sys.excepthook = show_crash
    dark(app)
    window = Window()
    window.show()
    if len(sys.argv) > 1:
        window.open_file(sys.argv[1])
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
