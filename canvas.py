"""The picture, and painting over it."""
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QWidget

from review import draw_stroke, draw_strokes

PEN, ERASER = "pen", "eraser"
ERASER_SCALE = 3  # the eraser is this much wider than the pen


class Canvas(QWidget):
    stroke_started = Signal()  # the window answers by pausing
    stroke_finished = Signal(int, dict)  # frame, stroke

    def __init__(self):
        super().__init__()
        self.frame = None  # number of the picture on the screen
        self.image = None
        self.tool = None  # PEN, ERASER or None
        self.color = "#ff2d2d"
        self.thickness = 6  # in thousandths of the picture's width
        self.can_paint = False  # the window says so: false while the picture asked for is still being decoded
        self._pixel_aspect = 1.0
        self._layer = None  # painted strokes of this frame
        self._stroke = None  # the one being painted now
        self._mouse = QPointF(-1000, -1000)
        self.setMinimumSize(320, 200)
        self.setMouseTracking(True)

    def set_film(self, pixel_aspect):
        self.frame = self.image = self._layer = self._stroke = None
        self._pixel_aspect = pixel_aspect
        self.update()

    def set_picture(self, frame, image, strokes):
        self.finish_stroke()  # a stroke belongs to the picture it was started on
        self.frame, self.image = frame, image
        self.set_strokes(strokes)

    def set_strokes(self, strokes):
        self._layer = draw_strokes(self.image.size(), strokes)
        self.update()

    def set_tool(self, tool):
        self.finish_stroke()
        self.tool = tool
        self.setCursor(Qt.CursorShape.BlankCursor if tool else Qt.CursorShape.ArrowCursor)
        self.update()

    # ---- where the picture is

    def _picture_rect(self):
        width, height = self.image.width() * self._pixel_aspect, self.image.height()
        scale = min(self.width() / width, self.height() / height)
        width, height = width * scale, height * scale
        return QRectF((self.width() - width) / 2, (self.height() - height) / 2, width, height)

    def _to_picture(self, position):
        rect = self._picture_rect()
        return [round((position.x() - rect.left()) * self.image.width() / rect.width(), 1),
                round((position.y() - rect.top()) * self.image.height() / rect.height(), 1)]

    def _stroke_width(self):
        width = self.thickness * self.image.width() / 1000 * (ERASER_SCALE if self.tool == ERASER else 1)
        return round(max(1.0, width), 1)

    # ---- mouse

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton or not self.tool or self.image is None:
            return
        self.stroke_started.emit()
        if self.can_paint:
            self._stroke = {"tool": self.tool, "color": self.color, "width": self._stroke_width(),
                            "points": [self._to_picture(event.position())]}
            draw_stroke(self._layer, self._stroke)
            self.update()

    def mouseMoveEvent(self, event):
        self._mouse = event.position()
        if self._stroke:
            points = self._stroke["points"]
            points.append(self._to_picture(event.position()))
            draw_stroke(self._layer, {**self._stroke, "points": points[-2:]})
        if self.tool:
            self.update()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.finish_stroke()

    def finish_stroke(self):
        stroke, self._stroke = self._stroke, None
        if stroke:
            self.stroke_finished.emit(self.frame, stroke)

    def leaveEvent(self, _event):
        self._mouse = QPointF(-1000, -1000)
        self.update()

    # ---- painting

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#101114"))
        if self.image is None:
            painter.setPen(QColor("#8a94a6"))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Drop a video here, or press Open")
            return
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        rect = self._picture_rect()
        painter.drawImage(rect, self.image)
        painter.drawImage(rect, self._layer)
        if self.tool:
            radius = self._stroke_width() * rect.width() / self.image.width() / 2
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QPen(QColor("white"), 1))
            painter.setBrush(QColor(self.color) if self.tool == PEN else Qt.BrushStyle.NoBrush)
            painter.drawEllipse(self._mouse, max(radius, 1.5), max(radius, 1.5))
