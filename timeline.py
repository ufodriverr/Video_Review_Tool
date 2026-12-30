"""The timeline: from the whole film down to single frames. One step to the right is always one frame."""
from bisect import bisect_left
from dataclasses import dataclass
from enum import Enum, auto

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QScrollBar, QVBoxLayout, QWidget

from review import PROBLEM, WORKED, time_text

TAG_COLORS = {WORKED: QColor("#3fb96b"), PROBLEM: QColor("#e5534b"), None: QColor("#8a94a6")}
RULER, CELLS = 20, 34  # heights
LANE, LANES = 17, 4
FEWEST = 8  # frames visible at the closest zoom
CELL_VISIBLE = 5  # pixels per frame from which every frame is drawn as its own cell
SCROLL_STEPS = 100  # scroll bar steps per frame
RULER_STEPS = [.1, .2, .5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1800, 3600]
GRIP = 6  # pixels on both sides of the chosen note's edge where the edge can be grabbed
DRAG_FROM = 4  # pixels the mouse must move before a press counts as a drag
SCROLL_TICK_MS = 30


class View(Enum):
    """What the visible part of the timeline does when the playhead moves."""
    KEEP = auto()  # stays where it is
    REVEAL = auto()  # moves just far enough to show the playhead
    FOLLOW = auto()  # turns the page when the playhead runs out of it; stays when the user has scrolled away


class Part(Enum):
    """What of a note the mouse holds."""
    WHOLE = auto()
    START = auto()
    END = auto()


@dataclass
class _Drag:
    note: object
    part: Part
    press_x: float
    grabbed: float  # frame under the mouse at the press, with fraction
    start: int  # the note's times at the press
    end: int | None
    last: int
    moving: bool = False  # True once the mouse went DRAG_FROM pixels
    x: float = 0.0  # where the mouse is now


class Timeline(QWidget):
    scrub_started = Signal()
    scrubbed = Signal(int)
    scrub_ended = Signal()
    note_clicked = Signal(object)
    note_grabbed = Signal()  # the mouse went down on the chosen note; the window answers by pausing
    note_dragged = Signal(object, int, object, int)  # note, new start, new end or None, frame to show
    note_drag_ended = Signal(object, int, object)  # note, start and end from before; after every grab

    def __init__(self):
        super().__init__()
        self._band = _Band(self)
        self._bar = QScrollBar(Qt.Orientation.Horizontal, focusPolicy=Qt.FocusPolicy.NoFocus)
        self._bar.valueChanged.connect(lambda value: self._band.look_at(value / SCROLL_STEPS, self._band.visible))
        layout = QVBoxLayout(self, spacing=0)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._band)
        layout.addWidget(self._bar)
        self._bar.installEventFilter(self)

    def eventFilter(self, target, event):
        """The wheel does the same over the bar as over the band; both are equally wide."""
        if target is self._bar and event.type() == QEvent.Type.Wheel:
            self._band.wheelEvent(event)
            return True
        return super().eventFilter(target, event)

    @property
    def dragging(self):
        """True while the mouse holds a note."""
        return self._band.drag is not None

    def cancel_drag(self):
        self._band.cancel_drag()

    def set_film(self, times):
        self._band.drop_drag()
        self._band.times = times
        self._band.playhead, self._band.mark, self._band.notes, self._band.selected = 0, None, [], None
        self._band.look_at(0, len(times))

    def set_playhead(self, frame, view):
        self._band.set_playhead(frame, view)

    def set_notes(self, notes, selected, mark):
        """mark: the frame of a marked start that has no end yet, or None."""
        self._band.notes, self._band.selected, self._band.mark = notes, selected, mark
        self._band.update()

    def view_changed(self):
        band = self._band
        self._bar.blockSignals(True)  # the bar only repeats what the band already shows
        self._bar.setPageStep(round(band.visible * SCROLL_STEPS))
        self._bar.setSingleStep(round(band.visible * SCROLL_STEPS / 10))
        self._bar.setRange(0, max(0, round((len(band.times) - band.visible) * SCROLL_STEPS)))
        self._bar.setValue(round(band.first * SCROLL_STEPS))
        self._bar.blockSignals(False)


class _Band(QWidget):
    def __init__(self, timeline):
        super().__init__()
        self._timeline = timeline
        self.times = []
        self.first = 0.0  # frame at the left edge, with fraction
        self.visible = 1.0  # how many frames fit into the width
        self.playhead = 0
        self.mark = None
        self.notes = []
        self.selected = None
        self._pan_from = None  # (mouse x, first) while the middle button is held
        self._scrubbing = False
        self.drag = None  # _Drag while the mouse holds the chosen note
        # Scrolls on while a note is held beyond the edge: a mouse that stands still sends no events.
        self._scroll_timer = QTimer(self, interval=SCROLL_TICK_MS)
        self._scroll_timer.timeout.connect(self._scroll_with_drag)
        self.setFixedHeight(RULER + CELLS + LANE * LANES + 4)
        self.setMouseTracking(True)

    # ---- frames and pixels

    def _x(self, frame):
        return (frame - self.first) * self.width() / self.visible

    def _frame_under(self, x):
        """With fraction, and also beyond the film."""
        return self.first + x * self.visible / self.width()

    def _frame_at(self, x):
        return max(0, min(len(self.times) - 1, int(self._frame_under(x))))

    def look_at(self, first, visible):
        count = max(1, len(self.times))
        self.visible = max(min(FEWEST, count), min(count, visible))
        self.first = max(0.0, min(count - self.visible, first))
        self._timeline.view_changed()
        self.update()

    def set_playhead(self, frame, view):
        was_in_view = self.first < self.playhead + 1 and self.playhead < self.first + self.visible
        self.playhead = frame
        if not self.first <= frame <= self.first + self.visible - 1:
            if view is View.FOLLOW and was_in_view:
                self.look_at(frame - self.visible * 0.05, self.visible)
            elif view is View.REVEAL:
                self.look_at(frame if frame < self.first else frame + 1 - self.visible, self.visible)
        self.update()

    # ---- mouse

    def wheelEvent(self, event):
        """Wheel: look further left or right, the playhead stays. Ctrl+wheel: zoom around the mouse."""
        event.accept()
        if not self.times:
            return
        turn = event.angleDelta()
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            share = event.position().x() / self.width()
            under_mouse = self.first + share * self.visible
            count = len(self.times)
            visible = max(min(FEWEST, count), min(count, self.visible * 1.4 ** (-turn.y() / 120)))
            self.look_at(under_mouse - share * visible, visible)
        else:
            self.look_at(self.first - (turn.x() or turn.y()) / 120 * self.visible / 8, self.visible)
        if self.drag and self.drag.moving:
            self._move_dragged()  # the note stays under the mouse

    def mousePressEvent(self, event):
        if not self.times:
            return
        if event.button() == Qt.MouseButton.MiddleButton:
            self._pan_from = (event.position().x(), self.first)
        elif event.button() == Qt.MouseButton.LeftButton:
            x = event.position().x()
            note, part = self._hit(event.position())
            if note is None:
                self._scrubbing = True
                self._timeline.scrub_started.emit()
                self._timeline.scrubbed.emit(self._frame_at(x))
            elif note is not self.selected:  # the first click only chooses
                self._timeline.note_clicked.emit(note)
            else:
                self._timeline.note_grabbed.emit()
                self.drag = _Drag(note, part, x, self._frame_under(x), note.start, note.end, note.last)
            self._show_cursor(event.position())

    def mouseMoveEvent(self, event):
        if self.drag and not event.buttons() & Qt.MouseButton.LeftButton:
            self._finish_drag()  # Windows gave the release to something else
        elif self.drag:
            self._drag_to(event.position())
        elif self._pan_from:
            x, first = self._pan_from
            self.look_at(first - (event.position().x() - x) * self.visible / self.width(), self.visible)
        elif self._scrubbing:
            self._timeline.scrubbed.emit(self._frame_at(event.position().x()))
        elif self.times:
            self._show_cursor(event.position())

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.MiddleButton:
            self._pan_from = None
        elif event.button() == Qt.MouseButton.LeftButton and self.drag:
            self._finish_drag()
        elif event.button() == Qt.MouseButton.LeftButton and self._scrubbing:
            self._scrubbing = False
            self._timeline.scrub_ended.emit()
        self._show_cursor(event.position())

    def _hit(self, position):
        """(note, Part) under the mouse, or (None, None). Only the chosen note has edges to grab."""
        rects = self._note_rects()
        chosen = next((rect for note, rect in rects if note is self.selected), None)
        if chosen and chosen.contains(position):
            inside = min(GRIP, chosen.width() / 4)  # a short note keeps a middle to hold it by
            if position.x() < chosen.left() + inside:
                return self.selected, Part.START
            if position.x() > chosen.right() - inside:
                return self.selected, Part.END
            return self.selected, Part.WHOLE
        for note, rect in reversed(rects):
            if rect.contains(position):
                return note, Part.WHOLE
        if chosen and chosen.adjusted(-GRIP, 0, GRIP, 0).contains(position):
            return self.selected, Part.START if position.x() < chosen.left() else Part.END
        return None, None

    def _show_cursor(self, position):
        if self.drag:
            part = self.drag.part
            shape = Qt.CursorShape.ClosedHandCursor if part is Part.WHOLE else Qt.CursorShape.SizeHorCursor
        else:
            note, part = self._hit(position)
            if note is None:
                shape = Qt.CursorShape.ArrowCursor
            elif note is not self.selected:
                shape = Qt.CursorShape.PointingHandCursor
            else:
                shape = Qt.CursorShape.OpenHandCursor if part is Part.WHOLE else Qt.CursorShape.SizeHorCursor
        self.setCursor(shape)

    # ---- dragging the chosen note

    def _drag_to(self, position):
        drag = self.drag
        drag.x = position.x()
        if not drag.moving:
            if abs(drag.x - drag.press_x) < DRAG_FROM:
                return
            drag.moving = True
        self._move_dragged()
        if 0 <= drag.x <= self.width():
            self._scroll_timer.stop()
        elif not self._scroll_timer.isActive():
            self._scroll_timer.start()

    def _scroll_with_drag(self):
        beyond = self.drag.x if self.drag.x < 0 else self.drag.x - self.width()
        share = 0.02 + 0.05 * min(abs(beyond), 200) / 200  # faster when the mouse is further out
        self.look_at(self.first + (share if beyond > 0 else -share) * self.visible, self.visible)
        self._move_dragged()

    def _move_dragged(self):
        """Always worked out from the times at the press, so nothing adds up on the way."""
        drag, film_end = self.drag, len(self.times) - 1
        by = round(self._frame_under(drag.x) - drag.grabbed)
        start, last = drag.start, drag.last
        if drag.part is Part.WHOLE:
            by = max(-start, min(by, max(0, film_end - last)))  # 0: a note that ends after a film made shorter
            start, last = start + by, last + by
        elif drag.part is Part.START:
            start = max(0, min(start + by, last, film_end))
        else:
            last = max(start, min(last + by, film_end))
        stays_moment = drag.end is None and start == last
        self._timeline.note_dragged.emit(drag.note, start, None if stays_moment else last,
                                         last if drag.part is Part.END else start)

    def _finish_drag(self):
        drag = self.drag
        self.drop_drag()
        self._timeline.note_drag_ended.emit(drag.note, drag.start, drag.end)
        if not drag.moving and drag.part is Part.WHOLE:
            self._timeline.note_clicked.emit(drag.note)

    def cancel_drag(self):
        drag = self.drag
        self.drop_drag()
        if drag.moving:
            self._timeline.note_dragged.emit(drag.note, drag.start, drag.end,
                                             drag.last if drag.part is Part.END else drag.start)
        self._timeline.note_drag_ended.emit(drag.note, drag.start, drag.end)

    def drop_drag(self):
        self.drag = None
        self._scroll_timer.stop()

    # ---- painting

    def _note_rects(self):
        """[(note, rectangle)]; notes that would cover each other go to the next lane."""
        rects, lane_ends = [], [float("-inf")] * LANES
        for note in self.notes:
            left = self._x(note.start)
            width = max(self._x(note.last + 1) - left, 9)
            lane = next((n for n, end in enumerate(lane_ends) if end <= left), LANES - 1)
            lane_ends[lane] = max(lane_ends[lane], left + width + 1)
            rects.append((note, QRectF(left, RULER + CELLS + 3 + lane * LANE, width, LANE - 3)))
        return rects

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#1b1d22"))
        if not self.times:
            return
        self._paint_cells(painter)
        self._paint_ruler(painter)
        self._paint_notes(painter)
        self._paint_playhead(painter)

    def _paint_cells(self, painter):
        cell = self.width() / self.visible
        area = QRectF(self._x(0), RULER, len(self.times) * cell, CELLS)
        painter.fillRect(area.intersected(QRectF(self.rect())), QColor("#343944"))
        if cell < CELL_VISIBLE:
            return
        number_every = next(n for n in (1, 2, 5, 10, 20, 50, 100) if n * cell >= 46)
        for frame in range(int(self.first), min(len(self.times), int(self.first + self.visible) + 2)):
            box = QRectF(self._x(frame), RULER, cell, CELLS)
            painter.fillRect(box, QColor("#3d4350" if frame % 2 else "#323742"))
            painter.setPen(QColor("#191b20"))
            painter.drawLine(box.topLeft(), box.bottomLeft())
            if frame % number_every == 0:
                painter.setPen(QColor("#c3c9d4"))
                space = QRectF(box.left() + 3, RULER, max(cell, 46) - 3, CELLS)
                painter.drawText(space, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, str(frame))

    def _paint_ruler(self, painter):
        begin = self.times[int(self.first)]
        end = self.times[min(len(self.times) - 1, int(self.first + self.visible))]
        per_second = self.width() / max(end - begin, 0.001)
        step = next((s for s in RULER_STEPS if s * per_second >= 80), RULER_STEPS[-1])
        painter.setPen(QColor("#9aa3b2"))
        for count in range(int(begin / step), int(end / step) + 1):
            frame = bisect_left(self.times, count * step - 0.0005)
            if frame < len(self.times):
                x = self._x(frame)
                painter.drawLine(QPointF(x, RULER - 6), QPointF(x, RULER))
                text = time_text(count * step)
                painter.drawText(QPointF(x + 3, RULER - 6), text[:-2] if step < 1 else text[:-4])

    def _paint_notes(self, painter):
        for note, rect in sorted(self._note_rects(), key=lambda pair: pair[0] is self.selected):  # chosen on top
            color = TAG_COLORS[note.tag]
            chosen = note is self.selected
            painter.setPen(QPen(QColor("white"), 2) if chosen else QPen(color.darker(150), 1))
            painter.setBrush(color)
            painter.drawRoundedRect(rect, 3, 3)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#15171b"))
            for frame in note.drawings:  # a dot where something is painted
                x = max(rect.left() + 4, min(rect.right() - 4, self._x(frame + 0.5)))
                painter.drawEllipse(QPointF(x, rect.center().y()), 2.5, 2.5)
            if chosen and rect.width() >= 4 * GRIP:  # the edges can be dragged
                painter.setBrush(QColor("white"))
                painter.drawRect(QRectF(rect.left(), rect.top(), 4, rect.height()))
                painter.drawRect(QRectF(rect.right() - 4, rect.top(), 4, rect.height()))
        if self.mark is not None:
            left, right = sorted((self._x(self.mark), self._x(self.playhead)))
            painter.fillRect(QRectF(left, RULER, right - left, CELLS), QColor(255, 200, 60, 60))
            painter.fillRect(QRectF(self._x(self.mark), RULER, 3, CELLS), QColor("#ffc83c"))

    def _paint_playhead(self, painter):
        cell = self.width() / self.visible
        x = self._x(self.playhead)
        if cell >= CELL_VISIBLE:
            painter.setPen(QPen(QColor("#4da3ff"), 2))
            painter.setBrush(QColor(77, 163, 255, 70))
            painter.drawRect(QRectF(x, RULER, cell, CELLS))
        else:
            painter.fillRect(QRectF(x + cell / 2 - 1, 0, 2, self.height()), QColor("#4da3ff"))
