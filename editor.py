"""Редактор аннотаций для скриншотов (ScreenGrab-OCR).

Простой Qt-редактор: карандаш, линии, прямоугольники, эллипсы, стрелки,
полупрозрачное выделение и текст. Результат возвращается как PIL.Image
того же размера, что и исходное изображение.
"""

from dataclasses import dataclass, field
from typing import List, Tuple

from PyQt5.QtCore import Qt, QPoint, QRect, QTimer, pyqtSignal
from PyQt5.QtGui import (
    QBrush, QColor, QFont, QIcon, QImage, QPainter, QPen, QPixmap,
)
from PyQt5.QtWidgets import (
    QApplication, QComboBox, QHBoxLayout, QInputDialog, QLabel, QMainWindow,
    QMessageBox, QPushButton, QShortcut, QSpinBox, QVBoxLayout, QWidget,
)
from PyQt5.QtGui import QKeySequence

from PIL import Image

Point = Tuple[int, int]

COLORS = [
    ("Красный", "#e63946"),
    ("Зелёный", "#2ecc71"),
    ("Синий", "#3498db"),
    ("Жёлтый", "#f1c40f"),
    ("Белый", "#ffffff"),
    ("Чёрный", "#111111"),
    ("Оранжевый", "#f39c12"),
    ("Фиолетовый", "#9b59b6"),
]

TOOLS = [
    ("pen", "✏️ Карандаш"),
    ("line", "📏 Линия"),
    ("rect", "▭ Прямоугольник"),
    ("ellipse", "◯ Эллипс"),
    ("arrow", "➡️ Стрелка"),
    ("highlight", "🟨 Выделение"),
    ("text", "🅰️ Текст"),
]


@dataclass
class Annotation:
    tool: str
    color: QColor
    width: int
    points: List[Point] = field(default_factory=list)
    text: str = ""


def pil_to_qimage(image: Image.Image) -> QImage:
    rgb = image.convert("RGB")
    w, h = rgb.size
    data = rgb.tobytes()
    return QImage(data, w, h, QImage.Format_RGB888).copy()


def qimage_to_pil(image: QImage) -> Image.Image:
    image = image.convertToFormat(QImage.Format_RGB888)
    w, h = image.width(), image.height()
    ptr = image.constBits()
    ptr.setsize(image.byteCount())
    data = bytes(ptr)
    stride = w * 3
    # QImage может выравнивать строки — пересобираем без padding
    rows = b"".join(data[y * image.bytesPerLine(): y * image.bytesPerLine() + stride]
                    for y in range(h))
    return Image.frombytes("RGB", (w, h), rows)


def draw_annotations(painter: QPainter, annotations: List[Annotation],
                     current: Annotation = None):
    items = list(annotations)
    if current is not None:
        items.append(current)
    for a in items:
        if not a.points:
            continue
        pen = QPen(a.color, a.width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)

        if a.tool == "pen":
            if len(a.points) >= 2:
                for p1, p2 in zip(a.points, a.points[1:]):
                    painter.drawLine(QPoint(*p1), QPoint(*p2))
            else:
                painter.drawPoint(QPoint(*a.points[0]))

        elif a.tool == "line":
            if len(a.points) >= 2:
                painter.drawLine(QPoint(*a.points[0]), QPoint(*a.points[-1]))

        elif a.tool in ("rect", "highlight", "ellipse"):
            p1, p2 = a.points[0], a.points[-1]
            r = QRect(min(p1[0], p2[0]), min(p1[1], p2[1]),
                      abs(p2[0] - p1[0]), abs(p2[1] - p1[1]))
            if a.tool == "highlight":
                c = QColor(a.color)
                c.setAlpha(90)
                painter.fillRect(r, QBrush(c))
                painter.setPen(QPen(a.color, max(1, a.width // 2)))
                painter.drawRect(r)
            elif a.tool == "rect":
                painter.drawRect(r)
            else:
                painter.drawEllipse(r)

        elif a.tool == "arrow":
            if len(a.points) >= 2:
                start, end = QPoint(*a.points[0]), QPoint(*a.points[-1])
                painter.drawLine(start, end)
                # Головка стрелки
                import math
                angle = math.atan2(end.y() - start.y(), end.x() - start.x())
                size = max(10, a.width * 4)
                for delta in (2.6, -2.6):
                    x = end.x() - size * math.cos(angle + delta)
                    y = end.y() - size * math.sin(angle + delta)
                    painter.drawLine(end, QPoint(int(x), int(y)))

        elif a.tool == "text":
            font = QFont()
            font.setPointSize(max(12, a.width * 3))
            painter.setFont(font)
            painter.drawText(QPoint(*a.points[0]), a.text)


class Canvas(QWidget):
    def __init__(self, image: QImage, editor: "ImageEditor"):
        super().__init__()
        self.editor = editor
        self.base = image
        self.annotations: List[Annotation] = []
        self.current: Annotation = None
        self.zoom = 1.0
        self.setMouseTracking(True)
        self.setCursor(Qt.CrossCursor)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet("background: #2b303b;")

    def set_zoom(self, zoom: float):
        self.zoom = max(0.1, min(1.0, zoom))
        self.setFixedSize(
            max(1, int(self.base.width() * self.zoom)),
            max(1, int(self.base.height() * self.zoom)),
        )
        self.update()

    def _pos(self, event) -> Point:
        return (int(event.pos().x() / self.zoom), int(event.pos().y() / self.zoom))

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.scale(self.zoom, self.zoom)
        painter.drawPixmap(0, 0, QPixmap.fromImage(self.base))
        draw_annotations(painter, self.annotations, self.current)
        painter.end()

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            return
        p = self._pos(event)
        tool = self.editor.tool
        if tool == "text":
            text, ok = QInputDialog.getText(
                self, "Текст", "Введите подпись:", text=self.editor.last_text
            )
            if ok and text:
                self.editor.last_text = text
                a = Annotation("text", self.editor.color, self.editor.width, [p], text)
                self.annotations.append(a)
            return
        self.current = Annotation(
            tool, self.editor.color, self.editor.width, [p]
        )
        self.update()

    def mouseMoveEvent(self, event):
        if self.current is None:
            return
        p = self._pos(event)
        if self.current.tool == "pen":
            if not self.current.points or self.current.points[-1] != p:
                self.current.points.append(p)
        else:
            self.current.points = [self.current.points[0], p]
        self.update()

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.LeftButton or self.current is None:
            return
        p = self._pos(event)
        if self.current.tool == "pen":
            if not self.current.points or self.current.points[-1] != p:
                self.current.points.append(p)
        else:
            self.current.points = [self.current.points[0], p]
        if len(self.current.points) >= 1:
            self.annotations.append(self.current)
        self.current = None
        self.update()

    def undo(self):
        if self.annotations:
            self.annotations.pop()
            self.update()

    def clear(self):
        self.annotations.clear()
        self.current = None
        self.update()

    def result(self) -> QImage:
        out = QImage(self.base.size(), QImage.Format_RGB888)
        out.fill(Qt.transparent)
        painter = QPainter(out)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.drawImage(0, 0, self.base)
        draw_annotations(painter, self.annotations)
        painter.end()
        return out


class ImageEditor(QMainWindow):
    """Модальный редактор. Сигнал imageReady возвращает размеченный PIL.Image."""

    imageReady = pyqtSignal(object)

    def __init__(self, image: Image.Image):
        super().__init__()
        self.setWindowTitle("Редактор скриншота — ScreenGrab-OCR")
        self.setWindowFlags(self.windowFlags() | Qt.WindowStaysOnTopHint)
        self.setWindowModality(Qt.ApplicationModal)
        try:
            self.setWindowIcon(QIcon("app.ico"))
        except Exception:
            pass

        self.tool = "pen"
        self.color = QColor(COLORS[0][1])
        self.width = 3
        self.last_text = ""

        qimage = pil_to_qimage(image)
        self.canvas = Canvas(qimage, self)

        screen = QApplication.primaryScreen().availableGeometry()
        max_w = screen.width() - 120
        max_h = screen.height() - 220
        zoom = min(1.0, max_w / qimage.width(), max_h / qimage.height())
        self.canvas.set_zoom(zoom)

        self.setCentralWidget(self.canvas)
        self._build_toolbar()
        QShortcut(QKeySequence("Ctrl+Z"), self, activated=self.canvas.undo)

    def _build_toolbar(self):
        bar = self.addToolBar("Инструменты")
        bar.setMovable(False)

        for key, label in TOOLS:
            btn = QPushButton(label)
            btn.setCheckable(True)
            btn.setChecked(key == self.tool)
            btn.clicked.connect(lambda checked=False, k=key: self._set_tool(k))
            bar.addWidget(btn)

        bar.addSeparator()
        self.color_combo = QComboBox()
        for name, hexv in COLORS:
            self.color_combo.addItem(name, hexv)
        self.color_combo.currentIndexChanged.connect(self._on_color)
        bar.addWidget(QLabel(" Цвет:"))
        bar.addWidget(self.color_combo)

        self.width_spin = QSpinBox()
        self.width_spin.setRange(1, 20)
        self.width_spin.setValue(self.width)
        self.width_spin.valueChanged.connect(self._on_width)
        bar.addWidget(QLabel(" Толщина:"))
        bar.addWidget(self.width_spin)

        bar.addSeparator()
        undo = QPushButton("↩️ Undo")
        undo.clicked.connect(self.canvas.undo)
        bar.addWidget(undo)
        clear = QPushButton("🗑️ Очистить")
        clear.clicked.connect(self.canvas.clear)
        bar.addWidget(clear)

        bar.addSeparator()
        done = QPushButton("✅ Готово")
        done.clicked.connect(self.accept)
        bar.addWidget(done)
        cancel = QPushButton("❌ Отмена")
        cancel.clicked.connect(self.reject)
        bar.addWidget(cancel)

    def _set_tool(self, key):
        self.tool = key

    def _on_color(self, index):
        self.color = QColor(self.color_combo.itemData(index))

    def _on_width(self, value):
        self.width = value

    def accept(self):
        result = qimage_to_pil(self.canvas.result())
        self.imageReady.emit(result)
        self.close()

    def reject(self):
        self.close()
