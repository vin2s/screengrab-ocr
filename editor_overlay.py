"""Полноэкранный редактор выделения в стиле Lightshot для ScreenGrab-OCR.

Функции:
- Замороженный фон экрана с затемнением вне выделенной области.
- Пунктирная рамка выделения с 8 маркерами изменения размера и перемещением.
- Бейдж размеров области (WxH) в левом верхнем углу выделения.
- Вертикальная панель инструментов рисования справа от выделения:
  Карандаш, Линия, Стрелка, Прямоугольник, Маркер, Текст, Цвет, Отменить (Ctrl+Z).
- Горизонтальная панель действий снизу справа от выделения:
  Копировать текст (OCR), Google Lens, Копировать скриншот, Сохранить, Закрыть.
- Колесо мыши регулирует толщину кисти/шрифта.
"""

import math
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

from PIL import Image
from PyQt5.QtCore import Qt, QPoint, QPointF, QRect, QRectF, QSize, pyqtSignal
from PyQt5.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QIcon,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QBrush,
    QPixmap,
    QPolygonF,
)
from PyQt5.QtWidgets import (
    QApplication,
    QColorDialog,
    QFrame,
    QGraphicsDropShadowEffect,
    QGridLayout,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)


# ---------------------------------------------------------------------------
# Конвертация PIL <-> QImage / QPixmap
# ---------------------------------------------------------------------------

def pil_to_qimage(pil_img: Image.Image) -> QImage:
    rgba = pil_img.convert("RGBA")
    w, h = rgba.size
    data = rgba.tobytes("raw", "RGBA")
    return QImage(data, w, h, w * 4, QImage.Format_RGBA8888).copy()


def pil_to_qpixmap(pil_img: Image.Image) -> QPixmap:
    return QPixmap.fromImage(pil_to_qimage(pil_img))


def qimage_to_pil(qimg: QImage) -> Image.Image:
    converted = qimg.convertToFormat(QImage.Format_RGBA8888)
    w, h = converted.width(), converted.height()
    ptr = converted.bits()
    ptr.setsize(h * converted.bytesPerLine())
    img = Image.frombytes(
        "RGBA", (w, h), bytes(ptr), "raw", "RGBA", converted.bytesPerLine(), 1
    )
    return img.convert("RGB")


# ---------------------------------------------------------------------------
# Модель аннотаций и их отрисовка
# ---------------------------------------------------------------------------

@dataclass
class Annotation:
    tool: str  # 'pen', 'line', 'arrow', 'rect', 'marker', 'text'
    color: QColor
    width: int
    points: List[QPointF] = field(default_factory=list)
    text: str = ""


def draw_annotation(painter: QPainter, item: Annotation) -> None:
    """Отрисовать одну аннотацию на QPainter (и на экране, и при экспорте)."""
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setRenderHint(QPainter.TextAntialiasing, True)

    if item.tool == "pen":
        if len(item.points) == 1:
            painter.setPen(Qt.NoPen)
            painter.setBrush(item.color)
            r = max(1.5, item.width / 2.0)
            painter.drawEllipse(item.points[0], r, r)
        elif len(item.points) > 1:
            pen = QPen(item.color, item.width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
            painter.setPen(pen)
            painter.setBrush(Qt.NoBrush)
            path = QPainterPath()
            path.moveTo(item.points[0])
            for i in range(1, len(item.points)):
                mid = (item.points[i - 1] + item.points[i]) * 0.5
                path.quadTo(item.points[i - 1], mid)
            path.lineTo(item.points[-1])
            painter.drawPath(path)

    elif item.tool == "marker":
        if item.points:
            c = QColor(item.color)
            c.setAlpha(95)
            pen = QPen(c, max(12, item.width * 5), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
            painter.setPen(pen)
            painter.setBrush(Qt.NoBrush)
            if len(item.points) == 1:
                painter.drawPoint(item.points[0])
            else:
                path = QPainterPath()
                path.moveTo(item.points[0])
                for pt in item.points[1:]:
                    path.lineTo(pt)
                painter.drawPath(path)

    elif item.tool == "line" and len(item.points) >= 2:
        pen = QPen(item.color, item.width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        painter.setPen(pen)
        painter.drawLine(item.points[0], item.points[-1])

    elif item.tool == "arrow" and len(item.points) >= 2:
        p1, p2 = item.points[0], item.points[-1]
        dx = p2.x() - p1.x()
        dy = p2.y() - p1.y()
        length = math.hypot(dx, dy)
        if length >= 1.0:
            angle = math.atan2(dy, dx)
            head_len = min(length * 0.55, max(13.0, item.width * 4.2))
            head_angle = math.radians(27)

            # Укорачиваем линию чуть-чуть, чтобы она не вылезала за острие стрелки
            shaft_end = QPointF(
                p2.x() - math.cos(angle) * (head_len * 0.65),
                p2.y() - math.sin(angle) * (head_len * 0.65),
            )
            pen = QPen(item.color, item.width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
            painter.setPen(pen)
            painter.drawLine(p1, shaft_end)

            wing1 = QPointF(
                p2.x() - head_len * math.cos(angle - head_angle),
                p2.y() - head_len * math.sin(angle - head_angle),
            )
            wing2 = QPointF(
                p2.x() - head_len * math.cos(angle + head_angle),
                p2.y() - head_len * math.sin(angle + head_angle),
            )
            painter.setPen(Qt.NoPen)
            painter.setBrush(item.color)
            painter.drawPolygon(QPolygonF([p2, wing1, wing2]))

    elif item.tool == "rect" and len(item.points) >= 2:
        pen = QPen(item.color, item.width, Qt.SolidLine, Qt.SquareCap, Qt.MiterJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        r = QRectF(item.points[0], item.points[-1]).normalized()
        painter.drawRect(r)

    elif item.tool == "text" and item.points and item.text:
        font_size = max(13, 10 + item.width * 2)
        font = QFont("Segoe UI", font_size, QFont.Bold)
        painter.setFont(font)
        pos = item.points[0]
        # Лёгкая контрастная тень, чтобы текст читался на любом фоне
        shadow_color = QColor(0, 0, 0, 140) if item.color.lightness() > 110 else QColor(255, 255, 255, 140)
        painter.setPen(shadow_color)
        painter.drawText(QPointF(pos.x() + 1, pos.y() + 1), item.text)
        painter.setPen(item.color)
        painter.drawText(pos, item.text)

    painter.restore()


# ---------------------------------------------------------------------------
# Векторные иконки (без внешних файлов, чёткие на любом DPI)
# ---------------------------------------------------------------------------

def _make_icon(draw_fn, size: int = 20) -> QIcon:
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.TextAntialiasing, True)
    draw_fn(p, size)
    p.end()
    return QIcon(pm)


def icon_pen() -> QIcon:
    def _draw(p: QPainter, s: int):
        pen = QPen(QColor("#3c4043"), 1.7, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        p.setPen(pen)
        # Корпус карандаша
        p.drawLine(QPointF(5, 15), QPointF(14.5, 5.5))
        p.drawLine(QPointF(7.2, 16.5), QPointF(16.5, 7.2))
        p.drawLine(QPointF(14.5, 5.5), QPointF(16.5, 7.2))
        p.drawLine(QPointF(5, 15), QPointF(4, 17.5))
        p.drawLine(QPointF(7.2, 16.5), QPointF(4, 17.5))
        # Волнистый штрих
        path = QPainterPath()
        path.moveTo(4, 17.5)
        path.cubicTo(7, 19, 10, 16.5, 15, 17.5)
        p.setPen(QPen(QColor("#666c72"), 1.2, Qt.SolidLine, Qt.RoundCap))
        p.drawPath(path)
    return _make_icon(_draw)


def icon_line() -> QIcon:
    def _draw(p: QPainter, s: int):
        p.setPen(QPen(QColor("#3c4043"), 2.0, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(4.5, 15.5), QPointF(15.5, 4.5))
    return _make_icon(_draw)


def icon_arrow() -> QIcon:
    def _draw(p: QPainter, s: int):
        p.setPen(QPen(QColor("#3c4043"), 2.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawLine(QPointF(4.5, 15.5), QPointF(14.5, 5.5))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#3c4043"))
        p.drawPolygon(QPolygonF([QPointF(16, 4), QPointF(9.5, 5), QPointF(15, 10.5)]))
    return _make_icon(_draw)


def icon_rect() -> QIcon:
    def _draw(p: QPainter, s: int):
        p.setPen(QPen(QColor("#3c4043"), 1.9, Qt.SolidLine, Qt.SquareCap, Qt.MiterJoin))
        p.setBrush(Qt.NoBrush)
        p.drawRect(QRectF(3.5, 5.0, 13.0, 10.0))
    return _make_icon(_draw)


def icon_marker() -> QIcon:
    def _draw(p: QPainter, s: int):
        # Жёлтый штрих маркера снизу
        p.setPen(QPen(QColor("#e5b800"), 3.2, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(4, 16.5), QPointF(16, 16.5))
        # Корпус маркера
        p.setPen(QPen(QColor("#3c4043"), 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(QColor("#5f6368"))
        poly = QPolygonF([
            QPointF(6.5, 13.5),
            QPointF(13.0, 4.5),
            QPointF(16.0, 6.8),
            QPointF(9.5, 15.0),
        ])
        p.drawPolygon(poly)
        p.drawLine(QPointF(6.5, 13.5), QPointF(5.0, 15.5))
    return _make_icon(_draw)


def icon_text() -> QIcon:
    def _draw(p: QPainter, s: int):
        font = QFont("Georgia", 13, QFont.Bold)
        p.setFont(font)
        p.setPen(QColor("#3c4043"))
        p.drawText(QRectF(0, 0, s, s), Qt.AlignCenter, "T")
    return _make_icon(_draw)


def icon_color(color: QColor) -> QIcon:
    def _draw(p: QPainter, s: int):
        p.setPen(QPen(QColor("#777777"), 1.2))
        p.setBrush(color)
        p.drawRoundedRect(QRectF(3.0, 3.0, 14.0, 14.0), 2.0, 2.0)
        # Маленький уголок-индикатор выпадающей палитры
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 210))
        p.drawPolygon(QPolygonF([QPointF(16.5, 13.0), QPointF(16.5, 16.5), QPointF(13.0, 16.5)]))
    return _make_icon(_draw)


def icon_undo() -> QIcon:
    def _draw(p: QPainter, s: int):
        pen = QPen(QColor("#3c4043"), 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        p.setPen(pen)
        path = QPainterPath()
        path.moveTo(6.5, 8.5)
        path.cubicTo(12.5, 6.5, 16.5, 9.5, 15.0, 15.0)
        p.drawPath(path)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#3c4043"))
        p.drawPolygon(QPolygonF([QPointF(3.5, 8.5), QPointF(8.5, 5.0), QPointF(8.5, 12.0)]))
    return _make_icon(_draw)


def icon_ocr() -> QIcon:
    def _draw(p: QPainter, s: int):
        # Уголки сканера + буквы текста
        pen = QPen(QColor("#2d6cdf"), 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        p.setPen(pen)
        # Левый верхний
        p.drawLine(QPointF(3, 6.5), QPointF(3, 3.5))
        p.drawLine(QPointF(3, 3.5), QPointF(6.5, 3.5))
        # Правый верхний
        p.drawLine(QPointF(13.5, 3.5), QPointF(17, 3.5))
        p.drawLine(QPointF(17, 3.5), QPointF(17, 6.5))
        # Левый нижний
        p.drawLine(QPointF(3, 13.5), QPointF(3, 16.5))
        p.drawLine(QPointF(3, 16.5), QPointF(6.5, 16.5))
        # Правый нижний
        p.drawLine(QPointF(13.5, 16.5), QPointF(17, 16.5))
        p.drawLine(QPointF(17, 16.5), QPointF(17, 13.5))
        # Линии текста
        p.setPen(QPen(QColor("#3c4043"), 1.7, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(6.2, 8.0), QPointF(13.8, 8.0))
        p.drawLine(QPointF(6.2, 10.8), QPointF(13.8, 10.8))
        p.drawLine(QPointF(6.2, 13.5), QPointF(11.0, 13.5))
    return _make_icon(_draw)


def icon_lens() -> QIcon:
    def _draw(p: QPainter, s: int):
        # Лупа / Google Lens
        p.setPen(QPen(QColor("#c57d15"), 2.0, Qt.SolidLine, Qt.RoundCap))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QRectF(3.5, 3.5, 10.0, 10.0))
        p.drawLine(QPointF(12.2, 12.2), QPointF(16.8, 16.8))
        # Центральная точка объектива
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#2d6cdf"))
        p.drawEllipse(QPointF(8.5, 8.5), 2.0, 2.0)
    return _make_icon(_draw)


def icon_copy() -> QIcon:
    def _draw(p: QPainter, s: int):
        p.setPen(QPen(QColor("#3c4043"), 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(QColor("#ffffff"))
        p.drawRoundedRect(QRectF(3.5, 3.5, 9.0, 11.0), 1.5, 1.5)
        p.setBrush(QColor("#eef2f6"))
        p.drawRoundedRect(QRectF(7.5, 6.0, 9.0, 11.0), 1.5, 1.5)
    return _make_icon(_draw)


def icon_save() -> QIcon:
    def _draw(p: QPainter, s: int):
        p.setPen(QPen(QColor("#3c4043"), 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(QColor("#eef2f6"))
        poly = QPolygonF([
            QPointF(3.5, 3.5),
            QPointF(13.5, 3.5),
            QPointF(16.5, 6.5),
            QPointF(16.5, 16.5),
            QPointF(3.5, 16.5),
        ])
        p.drawPolygon(poly)
        p.setBrush(QColor("#ffffff"))
        p.drawRect(QRectF(6.5, 3.5, 6.0, 4.5))
        p.setBrush(QColor("#397a4d"))
        p.drawRect(QRectF(6.0, 11.0, 8.0, 5.5))
    return _make_icon(_draw)


def icon_close() -> QIcon:
    def _draw(p: QPainter, s: int):
        p.setPen(QPen(QColor("#c62828"), 2.2, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(5.0, 5.0), QPointF(15.0, 15.0))
        p.drawLine(QPointF(15.0, 5.0), QPointF(5.0, 15.0))
    return _make_icon(_draw)


# ---------------------------------------------------------------------------
# Палитра быстрого выбора цвета
# ---------------------------------------------------------------------------

PRESET_COLORS = [
    "#e51c23", "#ff6d00", "#ffd600", "#2e7d32",
    "#00acc1", "#1e88e5", "#7b1fa2", "#d81b60",
    "#ffffff", "#bdbdbd", "#424242", "#000000",
]


class ColorPalettePopup(QFrame):
    """Компактная палитра цветов + кнопка произвольного цвета."""

    colorSelected = pyqtSignal(QColor)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("colorPopup")
        self.setStyleSheet(
            """
            QFrame#colorPopup {
                background: #f3f3f3;
                border: 1px solid #b0b4ba;
                border-radius: 6px;
            }
            QPushButton#swatch {
                border: 1px solid #888;
                border-radius: 3px;
            }
            QPushButton#swatch:hover {
                border: 2px solid #2d6cdf;
            }
            QPushButton#moreColor {
                background: #e6e8ec;
                color: #222;
                border: 1px solid #b5bac2;
                border-radius: 4px;
                padding: 3px 6px;
                font-size: 11px;
            }
            QPushButton#moreColor:hover {
                background: #d8e4f5;
                border-color: #4a90d9;
            }
            """
        )
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(12)
        shadow.setOffset(0, 2)
        shadow.setColor(QColor(0, 0, 0, 90))
        self.setGraphicsEffect(shadow)

        vbox = QVBoxLayout(self)
        vbox.setContentsMargins(6, 6, 6, 6)
        vbox.setSpacing(6)

        grid = QGridLayout()
        grid.setSpacing(4)
        for idx, hex_color in enumerate(PRESET_COLORS):
            btn = QPushButton()
            btn.setObjectName("swatch")
            btn.setFixedSize(22, 22)
            btn.setStyleSheet(f"QPushButton#swatch {{ background: {hex_color}; }}")
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda _=False, c=hex_color: self._pick(QColor(c)))
            grid.addWidget(btn, idx // 4, idx % 4)
        vbox.addLayout(grid)

        more = QPushButton("Другой цвет…")
        more.setObjectName("moreColor")
        more.setCursor(Qt.PointingHandCursor)
        more.clicked.connect(self._open_dialog)
        vbox.addWidget(more)
        self.adjustSize()

    def _pick(self, color: QColor):
        self.hide()
        self.colorSelected.emit(color)

    def _open_dialog(self):
        self.hide()
        color = QColorDialog.getColor(QColor("#e51c23"), self.parent(), "Выберите цвет")
        if color.isValid():
            self.colorSelected.emit(color)


# ---------------------------------------------------------------------------
# Стили общих панелей вокруг выделения (в стиле Lightshot)
# ---------------------------------------------------------------------------

_TOOLBAR_QSS = """
QFrame#lightToolbar {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                stop:0 #f7f7f7, stop:1 #e5e5e5);
    border: 1px solid #a8acb2;
    border-radius: 5px;
}
QToolButton {
    background: transparent;
    border: 1px solid transparent;
    border-radius: 4px;
    padding: 3px;
}
QToolButton:hover {
    background: #dce8f8;
    border: 1px solid #8bb5ea;
}
QToolButton:checked {
    background: #c4dcf7;
    border: 1px solid #3c82d6;
}
QToolButton:disabled {
    opacity: 0.35;
}
"""


def _apply_toolbar_shadow(widget: QWidget) -> None:
    shadow = QGraphicsDropShadowEffect(widget)
    shadow.setBlurRadius(10)
    shadow.setOffset(0, 2)
    shadow.setColor(QColor(0, 0, 0, 95))
    widget.setGraphicsEffect(shadow)


class DrawToolbar(QFrame):
    """Вертикальная панель инструментов рисования справа от выделения."""

    toolChanged = pyqtSignal(object)  # str или None
    colorButtonClicked = pyqtSignal()
    undoClicked = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("lightToolbar")
        self.setStyleSheet(_TOOLBAR_QSS)
        _apply_toolbar_shadow(self)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(3, 4, 3, 4)
        layout.setSpacing(2)

        self._tool_buttons = {}
        tools = [
            ("pen", icon_pen(), "Карандаш (свободное рисование)"),
            ("line", icon_line(), "Линия (Shift — 45°)"),
            ("arrow", icon_arrow(), "Стрелка"),
            ("rect", icon_rect(), "Прямоугольник (Shift — квадрат)"),
            ("marker", icon_marker(), "Маркер (полупрозрачный)"),
            ("text", icon_text(), "Текст"),
        ]

        for name, ico, tip in tools:
            btn = QToolButton(self)
            btn.setIcon(ico)
            btn.setIconSize(QSize(20, 20))
            btn.setFixedSize(28, 28)
            btn.setCheckable(True)
            btn.setToolTip(tip)
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda checked, t=name: self._on_tool_click(t, checked))
            layout.addWidget(btn)
            self._tool_buttons[name] = btn

        # Разделитель
        sep = QFrame(self)
        sep.setFrameShape(QFrame.HLine)
        sep.setStyleSheet("color: #c5c8ce;")
        sep.setFixedHeight(2)
        layout.addWidget(sep)

        # Выбор цвета
        self.btn_color = QToolButton(self)
        self.btn_color.setIcon(icon_color(QColor("#e51c23")))
        self.btn_color.setIconSize(QSize(20, 20))
        self.btn_color.setFixedSize(28, 28)
        self.btn_color.setToolTip("Цвет кисти / текста")
        self.btn_color.setCursor(Qt.PointingHandCursor)
        self.btn_color.clicked.connect(self.colorButtonClicked.emit)
        layout.addWidget(self.btn_color)

        # Отмена
        self.btn_undo = QToolButton(self)
        self.btn_undo.setIcon(icon_undo())
        self.btn_undo.setIconSize(QSize(20, 20))
        self.btn_undo.setFixedSize(28, 28)
        self.btn_undo.setToolTip("Отменить (Ctrl+Z)")
        self.btn_undo.setCursor(Qt.PointingHandCursor)
        self.btn_undo.setEnabled(False)
        self.btn_undo.clicked.connect(self.undoClicked.emit)
        layout.addWidget(self.btn_undo)

        self.adjustSize()

    def _on_tool_click(self, tool_name: str, checked: bool):
        for name, btn in self._tool_buttons.items():
            if name != tool_name:
                btn.setChecked(False)
        self.toolChanged.emit(tool_name if checked else None)

    def set_active_tool(self, tool_name: Optional[str]):
        for name, btn in self._tool_buttons.items():
            btn.setChecked(name == tool_name)

    def set_color(self, color: QColor):
        self.btn_color.setIcon(icon_color(color))

    def set_can_undo(self, enabled: bool):
        self.btn_undo.setEnabled(enabled)


class ActionToolbar(QFrame):
    """Горизонтальная панель действий снизу справа от выделения."""

    copyTextClicked = pyqtSignal()
    lensClicked = pyqtSignal()
    copyShotClicked = pyqtSignal()
    saveShotClicked = pyqtSignal()
    closeClicked = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("lightToolbar")
        self.setStyleSheet(_TOOLBAR_QSS)
        _apply_toolbar_shadow(self)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 3, 4, 3)
        layout.setSpacing(2)

        actions = [
            (icon_ocr(), "Скопировать текст — OCR (Ctrl+C)", self.copyTextClicked),
            (icon_lens(), "Поиск в Google Lens", self.lensClicked),
            (icon_copy(), "Скопировать скриншот (Ctrl+Shift+C)", self.copyShotClicked),
            (icon_save(), "Сохранить скриншот (Ctrl+S)", self.saveShotClicked),
        ]

        for ico, tip, sig in actions:
            btn = QToolButton(self)
            btn.setIcon(ico)
            btn.setIconSize(QSize(20, 20))
            btn.setFixedSize(28, 28)
            btn.setToolTip(tip)
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(sig.emit)
            layout.addWidget(btn)

        sep = QFrame(self)
        sep.setFrameShape(QFrame.VLine)
        sep.setStyleSheet("color: #c5c8ce;")
        sep.setFixedWidth(2)
        layout.addWidget(sep)

        btn_close = QToolButton(self)
        btn_close.setIcon(icon_close())
        btn_close.setIconSize(QSize(20, 20))
        btn_close.setFixedSize(28, 28)
        btn_close.setToolTip("Закрыть (Esc)")
        btn_close.setCursor(Qt.PointingHandCursor)
        btn_close.clicked.connect(self.closeClicked.emit)
        layout.addWidget(btn_close)

        self.adjustSize()


# ---------------------------------------------------------------------------
# Главный полноэкранный оверлей с выделением и рисованием
# ---------------------------------------------------------------------------

HANDLE_SIZE = 7
HANDLE_HIT = 10


class SelectionEditorOverlay(QWidget):
    """Полноэкранный замороженный оверлей: выделение + рисование + панели вокруг."""

    actionCopyText = pyqtSignal()
    actionCopyShot = pyqtSignal()
    actionSaveShot = pyqtSignal()
    actionLens = pyqtSignal()
    cancelled = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.setWindowFlags(
            Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
        )
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)

        self._frozen_pil: Optional[Image.Image] = None
        self._bg_pixmap: Optional[QPixmap] = None

        self._sel_rect: Optional[QRect] = None
        self._locked: bool = False

        # Взаимодействие мышью
        self._mode: Optional[str] = None  # 'select', 'move', 'resize', 'draw'
        self._resize_handle: Optional[str] = None
        self._drag_origin: Optional[QPoint] = None
        self._orig_rect: Optional[QRect] = None

        # Рисование
        self._active_tool: Optional[str] = None
        self._color: QColor = QColor("#e51c23")
        self._stroke_width: int = 3
        self._annotations: List[Annotation] = []
        self._draft: Optional[Annotation] = None

        # Дочерние панели (живут прямо внутри оверлея — не конфликтуют с фокусом/Z-order)
        self.draw_bar = DrawToolbar(self)
        self.draw_bar.hide()
        self.draw_bar.toolChanged.connect(self._on_tool_changed)
        self.draw_bar.colorButtonClicked.connect(self._toggle_color_popup)
        self.draw_bar.undoClicked.connect(self.undo)

        self.action_bar = ActionToolbar(self)
        self.action_bar.hide()
        self.action_bar.copyTextClicked.connect(self.actionCopyText.emit)
        self.action_bar.lensClicked.connect(self.actionLens.emit)
        self.action_bar.copyShotClicked.connect(self.actionCopyShot.emit)
        self.action_bar.saveShotClicked.connect(self.actionSaveShot.emit)
        self.action_bar.closeClicked.connect(self.cancel)

        self.color_popup = ColorPalettePopup(self)
        self.color_popup.hide()
        self.color_popup.colorSelected.connect(self._on_color_selected)

        # Инлайн-поле ввода текста
        self._text_input = QLineEdit(self)
        self._text_input.hide()
        self._text_input.setFrame(False)
        self._text_input.returnPressed.connect(self._commit_text)
        self._text_pos: Optional[QPoint] = None

    # --- Публичный API ---

    @property
    def locked(self) -> bool:
        return self._locked

    def is_editing_text(self) -> bool:
        return self._text_input.isVisible()

    def show_with_image(self, pil_image: Image.Image, initial_rect: Optional[QRect] = None):
        """Открыть оверлей с замороженным кадром экрана."""
        self._frozen_pil = pil_image
        self._bg_pixmap = pil_to_qpixmap(pil_image)

        self._annotations.clear()
        self._draft = None
        self._active_tool = None
        self._mode = None
        self._resize_handle = None
        self.draw_bar.set_active_tool(None)
        self.draw_bar.set_can_undo(False)
        self.color_popup.hide()
        self._text_input.hide()

        screen_geo = QApplication.primaryScreen().geometry()
        self.setGeometry(screen_geo)

        if initial_rect is not None and initial_rect.width() > 5 and initial_rect.height() > 5:
            self._sel_rect = initial_rect.intersected(self.rect())
            self._locked = True
            self._position_toolbars()
            self.draw_bar.show()
            self.action_bar.show()
            self.setCursor(Qt.ArrowCursor)
        else:
            self._sel_rect = None
            self._locked = False
            self.draw_bar.hide()
            self.action_bar.hide()
            self.setCursor(Qt.CrossCursor)

        self.showFullScreen()
        self.raise_()
        self.activateWindow()
        self.setFocus()
        self.update()

    def hide_overlay(self):
        self._commit_text()
        self.color_popup.hide()
        self.draw_bar.hide()
        self.action_bar.hide()
        self._locked = False
        self._sel_rect = None
        self._draft = None
        self.hide()

    def cancel(self):
        self.hide_overlay()
        self.cancelled.emit()

    def get_cropped_image(self, include_annotations: bool = True) -> Optional[Image.Image]:
        """Вернуть PIL.Image выделенной области (с аннотациями или чистый)."""
        if self._frozen_pil is None or self._sel_rect is None:
            return None
        self._commit_text()

        sel = self._sel_rect.normalized()
        if sel.width() < 2 or sel.height() < 2:
            return None

        img_w, img_h = self._frozen_pil.size
        sx = img_w / max(1, self.width())
        sy = img_h / max(1, self.height())

        x1 = max(0, min(img_w - 1, int(round(sel.left() * sx))))
        y1 = max(0, min(img_h - 1, int(round(sel.top() * sy))))
        x2 = max(x1 + 1, min(img_w, int(round((sel.right() + 1) * sx))))
        y2 = max(y1 + 1, min(img_h, int(round((sel.bottom() + 1) * sy))))

        cropped = self._frozen_pil.crop((x1, y1, x2, y2))
        if not include_annotations or not self._annotations:
            return cropped

        qimg = pil_to_qimage(cropped)
        painter = QPainter(qimg)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)
        painter.scale(sx, sy)
        painter.translate(-sel.left(), -sel.top())
        for item in self._annotations:
            draw_annotation(painter, item)
        painter.end()
        return qimage_to_pil(qimg)

    # --- Управление инструментами ---

    def _on_tool_changed(self, tool_name: Optional[str]):
        self._commit_text()
        self.color_popup.hide()
        self._active_tool = tool_name
        self._update_cursor(self.mapFromGlobal(self.cursor().pos()))

    def _toggle_color_popup(self):
        if self.color_popup.isVisible():
            self.color_popup.hide()
            return
        self.color_popup.adjustSize()
        btn_pos = self.draw_bar.mapTo(self, self.draw_bar.btn_color.pos())
        px = btn_pos.x() - self.color_popup.width() - 6
        if px < 8:
            px = self.draw_bar.geometry().right() + 6
        py = min(self.height() - self.color_popup.height() - 8, max(8, btn_pos.y()))
        self.color_popup.move(px, py)
        self.color_popup.show()
        self.color_popup.raise_()

    def _on_color_selected(self, color: QColor):
        self._color = color
        self.draw_bar.set_color(color)
        if self._text_input.isVisible():
            self._style_text_input()

    def undo(self):
        if self._text_input.isVisible():
            self._text_input.clear()
            self._text_input.hide()
            return
        if self._annotations:
            self._annotations.pop()
            self.draw_bar.set_can_undo(bool(self._annotations))
            self.update()

    # --- Ввод текста ---

    def _style_text_input(self):
        font_size = max(13, 10 + self._stroke_width * 2)
        font = QFont("Segoe UI", font_size, QFont.Bold)
        self._text_input.setFont(font)
        hex_c = self._color.name()
        bg = "rgba(0, 0, 0, 90)" if self._color.lightness() > 140 else "rgba(255, 255, 255, 190)"
        self._text_input.setStyleSheet(
            f"QLineEdit {{ color: {hex_c}; background: {bg}; "
            f"border: 1px dashed {hex_c}; border-radius: 3px; padding: 1px 4px; }}"
        )

    def _start_text_input(self, pos: QPoint):
        self._commit_text()
        self._text_pos = pos
        self._style_text_input()
        self._text_input.clear()
        fm = QFontMetrics(self._text_input.font())
        h = fm.height() + 8
        max_w = max(120, self._sel_rect.right() - pos.x() - 4) if self._sel_rect else 220
        self._text_input.setGeometry(pos.x(), pos.y() - h // 2, min(260, max_w), h)
        self._text_input.show()
        self._text_input.raise_()
        self._text_input.setFocus()

    def _commit_text(self):
        if not self._text_input.isVisible():
            return
        txt = self._text_input.text().strip()
        pos = self._text_pos
        fm = QFontMetrics(self._text_input.font())
        self._text_input.hide()
        self._text_input.clear()
        if txt and pos is not None:
            baseline_y = pos.y() + fm.ascent() // 2
            self._annotations.append(
                Annotation(
                    tool="text",
                    color=QColor(self._color),
                    width=self._stroke_width,
                    points=[QPointF(pos.x() + 4, baseline_y)],
                    text=txt,
                )
            )
            self.draw_bar.set_can_undo(True)
            self.update()
        self.setFocus()

    # --- Позиционирование панелей и маркеров ---

    def _handles(self) -> dict:
        if not self._sel_rect:
            return {}
        r = self._sel_rect
        mx = (r.left() + r.right()) // 2
        my = (r.top() + r.bottom()) // 2
        return {
            "tl": QPoint(r.left(), r.top()),
            "t": QPoint(mx, r.top()),
            "tr": QPoint(r.right(), r.top()),
            "r": QPoint(r.right(), my),
            "br": QPoint(r.right(), r.bottom()),
            "b": QPoint(mx, r.bottom()),
            "bl": QPoint(r.left(), r.bottom()),
            "l": QPoint(r.left(), my),
        }

    def _hit_handle(self, pos: QPoint) -> Optional[str]:
        if not self._locked or not self._sel_rect:
            return None
        for name, pt in self._handles().items():
            if abs(pos.x() - pt.x()) <= HANDLE_HIT and abs(pos.y() - pt.y()) <= HANDLE_HIT:
                return name
        return None

    def _position_toolbars(self):
        if not self._sel_rect:
            return
        r = self._sel_rect
        sw, sh = self.width(), self.height()
        gap = 6

        self.draw_bar.adjustSize()
        self.action_bar.adjustSize()
        dw, dh = self.draw_bar.width(), self.draw_bar.height()
        aw, ah = self.action_bar.width(), self.action_bar.height()

        # Вертикальная панель рисования: справа от выделения, выровнена по нижнему краю (как в Lightshot)
        dx = r.right() + gap
        if dx + dw > sw - 4:
            dx = r.left() - dw - gap
        if dx < 4:
            dx = max(4, r.right() - dw - gap)

        dy = r.bottom() - dh + 1
        if dy < 4:
            dy = max(4, r.top())
        if dy + dh > sh - 4:
            dy = max(4, sh - dh - 4)
        self.draw_bar.move(dx, dy)

        # Горизонтальная панель действий: снизу от выделения, выровнена по правому краю
        ax = r.right() - aw + 1
        if ax < 4:
            ax = max(4, r.left())
        if ax + aw > sw - 4:
            ax = max(4, sw - aw - 4)

        ay = r.bottom() + gap
        if ay + ah > sh - 4:
            ay = r.top() - ah - gap
        if ay < 4:
            ay = max(4, r.bottom() - ah - gap)
        self.action_bar.move(ax, ay)

    def _update_cursor(self, pos: QPoint):
        if not self._locked or not self._sel_rect:
            self.setCursor(Qt.CrossCursor)
            return

        handle = self._hit_handle(pos)
        if handle:
            cursors = {
                "tl": Qt.SizeFDiagCursor,
                "br": Qt.SizeFDiagCursor,
                "tr": Qt.SizeBDiagCursor,
                "bl": Qt.SizeBDiagCursor,
                "t": Qt.SizeVerCursor,
                "b": Qt.SizeVerCursor,
                "l": Qt.SizeHorCursor,
                "r": Qt.SizeHorCursor,
            }
            self.setCursor(cursors[handle])
            return

        if self._sel_rect.contains(pos):
            if self._active_tool == "text":
                self.setCursor(Qt.IBeamCursor)
            elif self._active_tool is not None:
                self.setCursor(Qt.CrossCursor)
            else:
                self.setCursor(Qt.SizeAllCursor)
        else:
            self.setCursor(Qt.ArrowCursor)

    # --- События мыши и клавиатуры ---

    def mousePressEvent(self, event):
        if event.button() == Qt.RightButton:
            # Правый клик снимает активный инструмент или закрывает палитру
            if self.color_popup.isVisible():
                self.color_popup.hide()
            elif self._active_tool is not None:
                self._active_tool = None
                self.draw_bar.set_active_tool(None)
                self._update_cursor(event.pos())
            return

        if event.button() != Qt.LeftButton:
            return

        pos = event.pos()
        if self.color_popup.isVisible():
            self.color_popup.hide()

        if self._text_input.isVisible():
            self._commit_text()

        # 1. Первичное выделение области
        if not self._locked:
            self._mode = "select"
            self._drag_origin = pos
            self._sel_rect = QRect(pos, pos)
            self.update()
            return

        # 2. Изменение размера за маркеры
        handle = self._hit_handle(pos)
        if handle:
            self._mode = "resize"
            self._resize_handle = handle
            self._drag_origin = pos
            self._orig_rect = QRect(self._sel_rect)
            return

        # 3. Внутри выделенной области: рисование или перемещение
        if self._sel_rect and self._sel_rect.contains(pos):
            if self._active_tool == "text":
                self._start_text_input(pos)
                return
            if self._active_tool is not None:
                self._mode = "draw"
                self._draft = Annotation(
                    tool=self._active_tool,
                    color=QColor(self._color),
                    width=self._stroke_width,
                    points=[QPointF(pos)],
                )
                self.update()
                return
            # Инструмент не выбран — перемещаем рамку
            self._mode = "move"
            self._drag_origin = pos
            self._orig_rect = QRect(self._sel_rect)

    def mouseMoveEvent(self, event):
        pos = event.pos()

        if self._mode == "select" and self._drag_origin is not None:
            self._sel_rect = QRect(self._drag_origin, pos).normalized()
            self.update()
            return

        if self._mode == "move" and self._orig_rect is not None and self._drag_origin is not None:
            delta = pos - self._drag_origin
            nr = self._orig_rect.translated(delta)
            # Не уводим за экран
            if nr.left() < 0:
                nr.moveLeft(0)
            if nr.top() < 0:
                nr.moveTop(0)
            if nr.right() >= self.width():
                nr.moveRight(self.width() - 1)
            if nr.bottom() >= self.height():
                nr.moveBottom(self.height() - 1)
            self._sel_rect = nr
            self._position_toolbars()
            self.update()
            return

        if self._mode == "resize" and self._orig_rect is not None:
            r = QRect(self._orig_rect)
            x = max(0, min(self.width() - 1, pos.x()))
            y = max(0, min(self.height() - 1, pos.y()))
            h = self._resize_handle or ""
            if "l" in h:
                r.setLeft(min(x, r.right() - 16))
            if "r" in h:
                r.setRight(max(x, r.left() + 16))
            if "t" in h:
                r.setTop(min(y, r.bottom() - 16))
            if "b" in h:
                r.setBottom(max(y, r.top() + 16))
            self._sel_rect = r
            self._position_toolbars()
            self.update()
            return

        if self._mode == "draw" and self._draft is not None:
            pt = QPointF(pos)
            # Зажимаем координаты внутри выделения
            if self._sel_rect:
                pt.setX(max(self._sel_rect.left(), min(self._sel_rect.right(), pt.x())))
                pt.setY(max(self._sel_rect.top(), min(self._sel_rect.bottom(), pt.y())))

            if self._draft.tool in ("pen", "marker"):
                self._draft.points.append(pt)
            else:
                # Поддержка Shift для ровных линий (45°) и квадратов
                if event.modifiers() & Qt.ShiftModifier:
                    p0 = self._draft.points[0]
                    dx, dy = pt.x() - p0.x(), pt.y() - p0.y()
                    if self._draft.tool == "rect":
                        side = max(abs(dx), abs(dy))
                        pt = QPointF(
                            p0.x() + math.copysign(side, dx if dx != 0 else 1),
                            p0.y() + math.copysign(side, dy if dy != 0 else 1),
                        )
                    else:
                        angle = round(math.atan2(dy, dx) / (math.pi / 4)) * (math.pi / 4)
                        dist = math.hypot(dx, dy)
                        pt = QPointF(p0.x() + math.cos(angle) * dist, p0.y() + math.sin(angle) * dist)
                if len(self._draft.points) == 1:
                    self._draft.points.append(pt)
                else:
                    self._draft.points[-1] = pt
            self.update()
            return

        self._update_cursor(pos)

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.LeftButton:
            return

        if self._mode == "select":
            self._mode = None
            if self._sel_rect and self._sel_rect.width() > 8 and self._sel_rect.height() > 8:
                self._locked = True
                self._position_toolbars()
                self.draw_bar.show()
                self.action_bar.show()
                self.draw_bar.raise_()
                self.action_bar.raise_()
                self._update_cursor(event.pos())
            else:
                self._sel_rect = None
            self.update()
            return

        if self._mode in ("move", "resize"):
            self._mode = None
            self._resize_handle = None
            self._orig_rect = None
            self._update_cursor(event.pos())
            return

        if self._mode == "draw":
            self._mode = None
            if self._draft is not None:
                valid = (
                    self._draft.tool in ("pen", "marker")
                    or (len(self._draft.points) >= 2 and (self._draft.points[0] - self._draft.points[-1]).manhattanLength() > 2)
                )
                if valid:
                    self._annotations.append(self._draft)
                    self.draw_bar.set_can_undo(True)
                self._draft = None
                self.update()

    def wheelEvent(self, event):
        if not self._locked:
            return
        delta = 1 if event.angleDelta().y() > 0 else -1
        self._stroke_width = max(1, min(18, self._stroke_width + delta))
        if self._text_input.isVisible():
            self._style_text_input()
        self.update()

    def keyPressEvent(self, event):
        key = event.key()
        mods = event.modifiers()

        if key == Qt.Key_Escape:
            if self._text_input.isVisible():
                self._text_input.hide()
                self._text_input.clear()
                self.setFocus()
                return
            if self.color_popup.isVisible():
                self.color_popup.hide()
                return
            self.cancel()
            return

        if (mods & Qt.ControlModifier) and key == Qt.Key_Z:
            self.undo()
            return

        if (mods & Qt.ControlModifier) and (mods & Qt.ShiftModifier) and key == Qt.Key_C:
            if self._locked:
                self.actionCopyShot.emit()
            return

        if (mods & Qt.ControlModifier) and key == Qt.Key_C:
            if self._locked and not self._text_input.isVisible():
                self.actionCopyText.emit()
            return

        if (mods & Qt.ControlModifier) and key == Qt.Key_S:
            if self._locked:
                self.actionSaveShot.emit()
            return

    # --- Отрисовка оверлея ---

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        # 1. Замороженный фон экрана
        if self._bg_pixmap is not None:
            painter.drawPixmap(self.rect(), self._bg_pixmap)
        else:
            painter.fillRect(self.rect(), QColor(20, 24, 32))

        # 2. Затемнение вне выделения
        dim = QColor(0, 0, 0, 125)
        if self._sel_rect is None or self._sel_rect.width() < 2 or self._sel_rect.height() < 2:
            painter.fillRect(self.rect(), dim)
            self._paint_top_hint(painter, "Выделите область мышью  •  Esc — отмена")
            return

        r = self._sel_rect.normalized()
        w, h = self.width(), self.height()
        # 4 прямоугольника затемнения вокруг выделения (внутри выделения 100% чётко!)
        painter.fillRect(QRect(0, 0, w, r.top()), dim)
        painter.fillRect(QRect(0, r.bottom() + 1, w, h - r.bottom() - 1), dim)
        painter.fillRect(QRect(0, r.top(), r.left(), r.height()), dim)
        painter.fillRect(QRect(r.right() + 1, r.top(), w - r.right() - 1, r.height()), dim)

        # 3. Аннотации (обрезаются по границам выделения)
        painter.save()
        painter.setClipRect(r)
        for item in self._annotations:
            draw_annotation(painter, item)
        if self._draft is not None:
            draw_annotation(painter, self._draft)
        painter.restore()

        # 4. Пунктирная рамка выделения (белая подложка + тёмный пунктир — видно на любом фоне)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(255, 255, 255, 220), 1, Qt.SolidLine))
        painter.drawRect(r)
        painter.setPen(QPen(QColor(30, 30, 30, 230), 1, Qt.DashLine))
        painter.drawRect(r)

        # 5. 8 маркеров изменения размера (как в Lightshot)
        if self._locked:
            half = HANDLE_SIZE // 2
            painter.setPen(QPen(QColor(255, 255, 255), 1))
            painter.setBrush(QColor(35, 35, 35))
            for pt in self._handles().values():
                painter.drawRect(pt.x() - half, pt.y() - half, HANDLE_SIZE, HANDLE_SIZE)

        # 6. Бейдж размеров области в левом верхнем углу выделения (как в Lightshot)
        self._paint_size_badge(painter, r)

    def _paint_top_hint(self, painter: QPainter, text: str):
        font = QFont("Segoe UI", 10)
        painter.setFont(font)
        fm = QFontMetrics(font)
        tw = fm.horizontalAdvance(text)
        th = fm.height()
        pill = QRect((self.width() - tw) // 2 - 14, 16, tw + 28, th + 12)
        painter.setPen(QPen(QColor(255, 255, 255, 40), 1))
        painter.setBrush(QColor(20, 24, 30, 200))
        painter.drawRoundedRect(pill, 6, 6)
        painter.setPen(QColor(235, 240, 248))
        painter.drawText(pill, Qt.AlignCenter, text)

    def _paint_size_badge(self, painter: QPainter, r: QRect):
        font = QFont("Segoe UI", 9, QFont.DemiBold)
        painter.setFont(font)
        label = f"{r.width()}x{r.height()}"
        if self._active_tool is not None:
            label += f"  •  {self._stroke_width}px"
        fm = QFontMetrics(font)
        tw = fm.horizontalAdvance(label)
        th = fm.height()
        bw = tw + 26
        bh = th + 8

        bx = r.left()
        by = r.top() - bh - 6
        if by < 4:
            by = r.top() + 6
            bx = r.left() + 6
        if bx + bw > self.width() - 4:
            bx = self.width() - bw - 4

        badge = QRect(bx, by, bw, bh)
        painter.setPen(QPen(QColor(255, 255, 255, 50), 1))
        painter.setBrush(QColor(32, 34, 38, 205))
        painter.drawRoundedRect(badge, 4, 4)

        # Маленькая иконка выделения слева от цифр
        ix = bx + 6
        iy = by + (bh - 8) // 2
        painter.setPen(QPen(QColor(210, 215, 220), 1, Qt.DotLine))
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(ix, iy, 8, 8)

        painter.setPen(QColor(245, 247, 250))
        painter.drawText(badge.adjusted(19, 0, -4, 0), Qt.AlignVCenter | Qt.AlignLeft, label)
