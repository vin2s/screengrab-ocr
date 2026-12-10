"""Mini OCR — Print Screen -> выбор области -> действия (текст / скриншот).

Клавиши перехватываются низкоуровневым системным хуком WH_KEYBOARD_LL:
Print Screen надёжно работает после любого числа使用和 модальных диалогов,
Ctrl+C копирует текст, когда активна область выделения.
"""

import ctypes
import math
import os
import random
import struct
import sys
import threading
import time
from dataclasses import dataclass
from ctypes import wintypes

import pyautogui
import pyperclip
import pytesseract
from PIL import Image, ImageEnhance, ImageOps
from PyQt5.QtCore import Qt, QRect, QPoint, QTimer, pyqtSignal, QObject
from PyQt5.QtGui import (
    QColor, QPainter, QPen, QPixmap, QIcon, QFont, QImage, QBrush,
)
from PyQt5.QtWidgets import (
    QApplication, QLabel, QVBoxLayout, QHBoxLayout, QWidget, QPushButton, QFileDialog,
    QSystemTrayIcon, QMenu, QAction, QInputDialog, QComboBox, QSpinBox,
)

import win32api
import win32con
import win32event

# В скомпилированном exe ресурсы лежат рядом с исполняемым файлом.
if getattr(sys, "frozen", False):
    _APP_DIR = os.path.dirname(os.path.abspath(sys.executable))
else:
    _APP_DIR = os.path.dirname(os.path.abspath(__file__))

# --- Звук затвора: генерируем короткий WAV один раз рядом со скриптом ---
_SHUTTER_WAV = os.path.join(_APP_DIR, "shutter.wav")


def _ensure_shutter_wav():
    if os.path.exists(_SHUTTER_WAV):
        return
    import wave
    rate = 44100
    count = int(0.17 * rate)
    rnd = random.Random(42)
    frames = bytearray()
    for i in range(count):
        t = i / rate
        env1 = math.exp(-t * 230) if t < 0.03 else 0.0
        env2 = math.exp(-(t - 0.055) * 170) if 0.055 <= t < 0.10 else 0.0
        env = min(1.0, env1 + env2)
        noise = rnd.uniform(-1, 1)
        tone = math.sin(2 * math.pi * 1750 * t) * 0.22
        value = int(max(-1.0, min(1.0, (noise * 0.75 + tone) * env)) * 32767)
        frames.extend(struct.pack("<h", value))
    with wave.open(_SHUTTER_WAV, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(bytes(frames))


_ensure_shutter_wav()

# --- Иконка трея: используем app.ico рядом со скриптом, иначе рисуем сами ---
_ICON_PATH = os.path.join(_APP_DIR, "app.ico")


def _ensure_icon():
    if os.path.exists(_ICON_PATH):
        return _ICON_PATH
    # Рисуем простую иконку «экран + текста» и сохраняем как ICO
    from PIL import ImageDraw
    size = 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((6, 10, 58, 46), radius=5, fill=(38, 48, 64, 255),
                        outline=(90, 220, 150, 255), width=3)
    d.rectangle((28, 46, 36, 54), fill=(90, 220, 150, 255))
    d.rounded_rectangle((20, 52, 44, 57), radius=2, fill=(90, 220, 150, 255))
    # Lines of "text"
    for i, yy in enumerate((18, 25, 32)):
        d.line((14, yy, 44 - i * 5, yy), fill=(230, 240, 250, 255), width=2)
    img.save(_ICON_PATH, format="ICO", sizes=[(64, 64), (32, 32), (16, 16)])
    return _ICON_PATH


try:
    import winsound
    def play_shutter():
        winsound.PlaySound(
            _SHUTTER_WAV, winsound.SND_FILENAME | winsound.SND_ASYNC
        )
except Exception:
    def play_shutter():
        pass

# --- Tesseract: сначала ищем bundled-копию рядом с программой, затем системную ---
_BUNDLED_TESSERACT = os.path.join(_APP_DIR, "tesseract.exe")
_SYSTEM_TESSERACT = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
if sys.platform == "win32":
    if os.path.exists(_BUNDLED_TESSERACT):
        pytesseract.pytesseract.tesseract_cmd = _BUNDLED_TESSERACT
    elif os.path.exists(_SYSTEM_TESSERACT):
        pytesseract.pytesseract.tesseract_cmd = _SYSTEM_TESSERACT

_TESSDATA = os.path.join(_APP_DIR, "tessdata")
if os.path.isdir(_TESSDATA):
    os.environ["TESSDATA_PREFIX"] = _TESSDATA

LANG = "rus+eng"

# --- Win32 keyboard hook ---
WH_KEYBOARD_LL = 13
WM_KEYDOWN = 0x100
WM_SYSKEYDOWN = 0x104
VK_SNAPSHOT = 0x2C
VK_CONTROL = 0x11
VK_MENU = 0x12       # Alt
VK_C = 0x43
VK_Q = 0x51
VK_ESCAPE = 0x1B


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(wintypes.ULONG)),
    ]


HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)

# Явно задаём типы аргументов, чтобы указатель lParam не обрезался до int.
_user32 = ctypes.windll.user32
_user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
_user32.CallNextHookEx.restype = ctypes.c_ssize_t
_user32.SetWindowsHookExW.argtypes = [
    ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD
]
_user32.SetWindowsHookExW.restype = wintypes.HHOOK
_user32.GetMessageW.argtypes = [
    ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT
]
_user32.GetMessageW.restype = ctypes.c_int


class KeyboardHookThread(threading.Thread):
    """Глобальный низкоуровневый хук клавиатуры + собственный message loop."""

    def __init__(self, controller):
        super().__init__(daemon=True)
        self.controller = controller
        self._hook = None
        self._callback = None
        self.user32 = _user32

    def run(self):
        def callback(nCode, wParam, lParam):
            try:
                if nCode >= 0 and wParam in (WM_KEYDOWN, WM_SYSKEYDOWN):
                    kb = ctypes.cast(lParam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                    vk = kb.vkCode
                    ctrl = win32api.GetAsyncKeyState(VK_CONTROL) & 0x8000
                    alt = win32api.GetAsyncKeyState(VK_MENU) & 0x8000

                    if vk == VK_SNAPSHOT:
                        self.controller.sig_snapshot.emit()
                        return 1  # не даём системе сделать свой скриншот

                    if vk == VK_C and ctrl and not alt:
                        if self.controller.active:
                            self.controller.sig_copy.emit()
                            return 1

                    if vk == VK_Q and ctrl and alt:
                        self.controller.sig_quit.emit()
                        return 1
            except Exception:
                pass
            return self.user32.CallNextHookEx(self._hook, nCode, wParam, lParam)

        self._callback = HOOKPROC(callback)
        self._hook = self.user32.SetWindowsHookExW(
            WH_KEYBOARD_LL, self._callback, 0, 0
        )
        if not self._hook:
            print("[mini-ocr] не удалось установить хук клавиатуры", flush=True)
            return
        print("[mini-ocr] клавиатурный хук установлен", flush=True)

        msg = wintypes.MSG()
        while self.user32.GetMessageW(ctypes.byref(msg), 0, 0, 0) > 0:
            self.user32.TranslateMessage(ctypes.byref(msg))
            self.user32.DispatchMessageW(ctypes.byref(msg))

        self.user32.UnhookWindowsHookEx(self._hook)
        self._hook = None


# --- Аннотации для рисования прямо на оверлее ---
def pil_to_qimage(image):
    rgb = image.convert("RGB")
    w, h = rgb.size
    return QImage(rgb.tobytes(), w, h, QImage.Format_RGB888).copy()


def qimage_to_pil(image):
    image = image.convertToFormat(QImage.Format_RGB888)
    w, h = image.width(), image.height()
    ptr = image.constBits()
    ptr.setsize(image.byteCount())
    data = bytes(ptr)
    stride = w * 3
    rows = b"".join(data[y * image.bytesPerLine(): y * image.bytesPerLine() + stride]
                    for y in range(h))
    return Image.frombytes("RGB", (w, h), rows)


@dataclass
class Annotation:
    tool: str
    color: QColor
    width: int
    points: list = None
    text: str = ""

    def __post_init__(self):
        if self.points is None:
            self.points = []


def draw_annotations(painter, annotations, current=None):
    items = list(annotations)
    if current is not None:
        items.append(current)
    for a in items:
        if not a.points:
            continue
        painter.setPen(QPen(a.color, a.width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.setBrush(Qt.NoBrush)
        p = a.points
        if a.tool == "pen":
            if len(p) >= 2:
                for p1, p2 in zip(p, p[1:]):
                    painter.drawLine(QPoint(*p1), QPoint(*p2))
            else:
                painter.drawPoint(QPoint(*p[0]))
        elif a.tool == "line":
            if len(p) >= 2:
                painter.drawLine(QPoint(*p[0]), QPoint(*p[-1]))
        elif a.tool in ("rect", "highlight", "ellipse"):
            r = QRect(min(p[0][0], p[-1][0]), min(p[0][1], p[-1][1]),
                      abs(p[-1][0] - p[0][0]), abs(p[-1][1] - p[0][1]))
            if a.tool == "highlight":
                c = QColor(a.color); c.setAlpha(90)
                painter.fillRect(r, QBrush(c))
                painter.setPen(QPen(a.color, max(1, a.width // 2)))
                painter.drawRect(r)
            elif a.tool == "rect":
                painter.drawRect(r)
            else:
                painter.drawEllipse(r)
        elif a.tool == "arrow":
            if len(p) >= 2:
                import math
                s, e = QPoint(*p[0]), QPoint(*p[-1])
                painter.drawLine(s, e)
                ang = math.atan2(e.y() - s.y(), e.x() - s.x())
                size = max(10, a.width * 4)
                for d in (2.6, -2.6):
                    painter.drawLine(e, QPoint(int(e.x() - size * math.cos(ang + d)),
                                               int(e.y() - size * math.sin(ang + d))))
        elif a.tool == "text":
            font = QFont(); font.setPointSize(max(12, a.width * 3))
            painter.setFont(font)
            painter.drawText(QPoint(*p[0]), a.text)


class SelectionOverlay(QWidget):
    """Полупрозрачный слой: выделение рамкой + рисование поверх кадра."""

    cancelled = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setWindowState(Qt.WindowFullScreen)
        self.setWindowOpacity(0.45)
        self.setCursor(Qt.CrossCursor)
        self.start = None
        self.end = None
        self.locked = False
        self.draw_mode = False
        self.image = None       # QImage зафиксированного кадра (весь экран)
        self.image_rect = None  # QRect области в координатах экрана
        self.annotations = []
        self.current = None
        self.tool = "pen"
        self.color = QColor("#e63946")
        self.width = 3
        self.done_callback = None
        self.cancel_callback = None

    def show_overlay(self):
        self.start = None
        self.end = None
        self.locked = False
        self.setWindowOpacity(0.45)
        self.setCursor(Qt.CrossCursor)
        self.showFullScreen()
        self.raise_()
        self.activateWindow()
        self.setFocus()

    def lock_region(self, x, y, w, h):
        """Зафиксировать область, оставив подсветку видимой."""
        self.start = (x, y)
        self.end = (x + w, y + h)
        self.locked = True
        self.setWindowOpacity(0.55)
        self.setCursor(Qt.ArrowCursor)
        self.showFullScreen()
        self.raise_()
        self.update()

    def unlock(self):
        self.locked = False
        self.start = None
        self.end = None
        self.setWindowOpacity(0.45)
        self.setCursor(Qt.CrossCursor)
        self.showFullScreen()
        self.raise_()
        self.update()

    def hide_overlay(self):
        self.locked = False
        self.start = None
        self.end = None
        self.close()

    def set_start(self, x, y):
        self.start = (x, y)
        self.end = (x, y)
        self.update()

    def set_end(self, x, y):
        self.end = (x, y)
        self.update()

    # --- Рисование прямо на оверлее ---
    def start_drawing(self, image_qimage, image_rect, done_cb, cancel_cb):
        self.draw_mode = True
        self.locked = True
        self.image = image_qimage
        self.image_rect = image_rect           # QRect в координатах экрана
        self.annotations = []
        self.current = None
        self.done_callback = done_cb
        self.cancel_callback = cancel_cb
        self.setWindowOpacity(1.0)
        self.setCursor(Qt.CrossCursor)
        self.showFullScreen()
        self.raise_()
        self.setFocus()
        self.update()

    def stop_drawing(self):
        self.draw_mode = False
        self.image = None
        self.image_rect = None
        self.annotations = []
        self.current = None
        self.close()

    def _local_pos(self, event):
        """Координаты мыши внутри изображения."""
        if self.image_rect is None:
            return (event.pos().x(), event.pos().y())
        return (event.pos().x() - self.image_rect.left(),
                event.pos().y() - self.image_rect.top())

    def mousePressEvent(self, event):
        if not self.draw_mode or event.button() != Qt.LeftButton:
            return
        p = self._local_pos(event)
        if self.tool == "text":
            text, ok = QInputDialog.getText(self, "Текст", "Подпись:")
            if ok and text:
                self.annotations.append(
                    Annotation("text", self.color, self.width, [p], text)
                )
                self.update()
            return
        self.current = Annotation(self.tool, self.color, self.width, [p])
        self.update()

    def mouseMoveEvent(self, event):
        if not self.draw_mode or self.current is None:
            return
        p = self._local_pos(event)
        if self.current.tool == "pen":
            if not self.current.points or self.current.points[-1] != p:
                self.current.points.append(p)
        else:
            self.current.points = [self.current.points[0], p]
        self.update()

    def mouseReleaseEvent(self, event):
        if not self.draw_mode or event.button() != Qt.LeftButton or self.current is None:
            return
        p = self._local_pos(event)
        if self.current.tool == "pen":
            if not self.current.points or self.current.points[-1] != p:
                self.current.points.append(p)
        else:
            self.current.points = [self.current.points[0], p]
        if self.current.points:
            self.annotations.append(self.current)
        self.current = None
        self.update()

    def undo_draw(self):
        if self.annotations:
            self.annotations.pop()
            self.update()

    def clear_draw(self):
        self.annotations.clear()
        self.current = None
        self.update()

    def result_image(self):
        """Применить аннотации и вернуть QImage области."""
        if self.image is None:
            return None
        out = QImage(self.image.size(), QImage.Format_RGB888)
        painter = QPainter(out)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.drawImage(0, 0, self.image)
        draw_annotations(painter, self.annotations)
        painter.end()
        return out

    def paintEvent(self, event):
        if self.draw_mode:
            painter = QPainter(self)
            painter.setRenderHint(QPainter.Antialiasing)
            # Затемняем всё, кроме области
            painter.fillRect(self.rect(), QColor(10, 12, 16))
            if self.image and self.image_rect:
                painter.drawImage(self.image_rect.topLeft(), self.image)
                painter.save()
                painter.translate(self.image_rect.topLeft())
                draw_annotations(painter, self.annotations, self.current)
                painter.restore()
                painter.setPen(QPen(QColor(90, 220, 150), 2, Qt.DashLine))
                painter.drawRect(self.image_rect)
            painter.end()
            return

        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(15, 20, 28))
        painter.setPen(QColor(220, 230, 245))
        hint = (
            "Выберите действие на панели или нажмите Ctrl+C для текста  •  Esc — отмена"
            if self.locked else
            "Выделите рамкой область  •  Esc — отмена"
        )
        painter.drawText(
            self.rect().adjusted(0, 20, 0, 0), Qt.AlignHCenter | Qt.AlignTop, hint
        )
        if self.start and self.end:
            r = QRect(
                min(self.start[0], self.end[0]),
                min(self.start[1], self.end[1]),
                abs(self.end[0] - self.start[0]),
                abs(self.end[1] - self.start[1]),
            )
            painter.fillRect(self.rect(), QColor(0, 0, 0, 90))
            painter.setCompositionMode(QPainter.CompositionMode_Source)
            painter.fillRect(r, QColor(255, 255, 255, 18))
            painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
            # Рамка при выборе всегда видна (чекбокс влияет только на результат)
            painter.setPen(QPen(QColor(90, 220, 150), 2, Qt.DashLine))
            painter.drawRect(r)
            painter.setPen(QColor(255, 255, 255))
            painter.drawText(
                r.adjusted(4, 4, -4, -4), Qt.AlignBottom | Qt.AlignRight,
                f"{r.width()} x {r.height()}",
            )


DRAW_TOOLS = [
    ("pen", "✏️"), ("line", "📏"), ("rect", "▭"), ("ellipse", "◯"),
    ("arrow", "➡️"), ("highlight", "🟨"), ("text", "🅰"),
]
DRAW_COLORS = ["#e63946", "#2ecc71", "#3498db", "#f1c40f",
               "#ffffff", "#111111", "#f39c12", "#9b59b6"]


class DrawBar(QWidget):
    """Панель инструментов рисования поверх оверлея."""

    def __init__(self, overlay, on_done, on_cancel):
        super().__init__()
        self.overlay = overlay
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setStyleSheet("""
            QWidget#bar { background: #20262f; border: 1px solid #3a4452;
                          border-radius: 8px; }
            QPushButton { background: #2b313b; color: white; border: 1px solid #3a4452;
                          border-radius: 5px; padding: 5px 8px; font-size: 14px; }
            QPushButton:checked { background: #2d6cdf; border-color: #5a8ef0; }
            QPushButton#done { background: #397a4d; }
            QPushButton#cancel { background: #a33; }
            QLabel { color: #cfd6e4; }
        """)
        self.setObjectName("bar")
        row = QHBoxLayout(self)
        row.setContentsMargins(8, 6, 8, 6)
        row.setSpacing(5)

        self.tool_btns = {}
        for key, label in DRAW_TOOLS:
            b = QPushButton(label)
            b.setCheckable(True)
            b.setChecked(key == "pen")
            b.clicked.connect(lambda checked=False, k=key: self._set_tool(k))
            row.addWidget(b)
            self.tool_btns[key] = b

        row.addWidget(QLabel("│"))
        for hexv in DRAW_COLORS:
            b = QPushButton()
            b.setFixedSize(22, 22)
            b.setStyleSheet(f"background: {hexv}; border: 1px solid #666; border-radius: 4px;")
            b.clicked.connect(lambda checked=False, c=hexv: self._set_color(c))
            row.addWidget(b)

        row.addWidget(QLabel("│"))
        self.spin = QSpinBox()
        self.spin.setRange(1, 20)
        self.spin.setValue(3)
        self.spin.valueChanged.connect(self._set_width)
        row.addWidget(self.spin)

        row.addWidget(QLabel("│"))
        b = QPushButton("↩"); b.clicked.connect(overlay.undo_draw); row.addWidget(b)
        b = QPushButton("🗑"); b.clicked.connect(overlay.clear_draw); row.addWidget(b)

        row.addWidget(QLabel("│"))
        b = QPushButton("✅ Готово"); b.setObjectName("done")
        b.clicked.connect(on_done); row.addWidget(b)
        b = QPushButton("❌"); b.setObjectName("cancel")
        b.clicked.connect(on_cancel); row.addWidget(b)
        self.adjustSize()

    def _set_tool(self, key):
        for k, b in self.tool_btns.items():
            b.setChecked(k == key)
        self.overlay.tool = key

    def _set_color(self, hexv):
        self.overlay.color = QColor(hexv)

    def _set_width(self, value):
        self.overlay.width = value

    def show_at_top(self):
        screen = QApplication.primaryScreen().availableGeometry()
        self.adjustSize()
        self.move(screen.left() + (screen.width() - self.width()) // 2, screen.top() + 8)
        self.show()
        self.raise_()


class Toast(QWidget):
    """Всплывающее уведомление в правом нижнем углу."""

    def __init__(self, text, ok=True):
        super().__init__()
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setStyleSheet(
            f"""
            QWidget {{ background: {'#1e3a2a' if ok else '#3a2020'};
                       border: 1px solid {'#5ad096' if ok else '#e07070'};
                       border-radius: 8px; }}
            QLabel {{ color: #eef3f8; font-size: 12px; padding: 10px 14px; }}
            """
        )
        layout = QVBoxLayout(self)
        label = QLabel(text)
        label.setWordWrap(True)
        label.setMaximumWidth(380)
        layout.addWidget(label)
        self.adjustSize()
        screen = QApplication.primaryScreen().availableGeometry()
        self.move(screen.right() - self.width() - 16, screen.bottom() - self.height() - 16)


class ActionBar(QWidget):
    """Панель с четырьмя кнопками под выделенной областью."""

    def __init__(self, on_copy_text, on_copy_shot, on_save_shot, on_lens, on_edit):
        super().__init__()
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setStyleSheet(
            """
            QWidget#bar { background: #20262f; border: 1px solid #3a4452;
                          border-radius: 8px; }
            QPushButton { background: #2d6cdf; color: white; border: none;
                          border-radius: 5px; padding: 7px 12px; font-weight: 600; }
            QPushButton:hover { background: #3a7bef; }
            QPushButton#copyshot { background: #7a4bb5; }
            QPushButton#copyshot:hover { background: #8d5cc9; }
            QPushButton#save { background: #397a4d; }
            QPushButton#save:hover { background: #45935c; }
            QPushButton#lens { background: #c5851b; }
            QPushButton#lens:hover { background: #d9992f; }
            QPushButton#edit { background: #b03a7a; }
            QPushButton#edit:hover { background: #c94a8c; }
            """
        )
        self.setObjectName("bar")
        row = QHBoxLayout(self)
        row.setContentsMargins(8, 8, 8, 8)
        row.setSpacing(8)

        btn_text = QPushButton("📋 Скопировать текст (Ctrl+C)")
        btn_text.clicked.connect(on_copy_text)
        row.addWidget(btn_text)

        btn_copyshot = QPushButton("🖼️ Скопировать скриншот")
        btn_copyshot.setObjectName("copyshot")
        btn_copyshot.clicked.connect(on_copy_shot)
        row.addWidget(btn_copyshot)

        btn_save = QPushButton("💾 Сохранить скриншот")
        btn_save.setObjectName("save")
        btn_save.clicked.connect(on_save_shot)
        row.addWidget(btn_save)

        btn_lens = QPushButton("🔍 Поиск в Гугл")
        btn_lens.setObjectName("lens")
        btn_lens.clicked.connect(on_lens)
        row.addWidget(btn_lens)

        btn_edit = QPushButton("✏️ Редактировать")
        btn_edit.setObjectName("edit")
        btn_edit.clicked.connect(on_edit)
        row.addWidget(btn_edit)

        self.adjustSize()

    def show_near(self, x, y, w, h):
        self.adjustSize()
        screen = QApplication.primaryScreen().availableGeometry()
        px = x + w // 2 - self.width() // 2
        px = max(screen.left() + 8, min(px, screen.right() - self.width() - 8))
        py = y + h + 12
        if py + self.height() > screen.bottom() - 8:
            py = max(screen.top() + 8, y - self.height() - 12)
        self.move(px, py)
        self.show()
        self.raise_()


class Controller(QObject):
    """Связывает системный хук и Qt-оверлей."""

    sig_snapshot = pyqtSignal()
    sig_full = pyqtSignal()
    sig_select = pyqtSignal()
    sig_copy = pyqtSignal()
    sig_quit = pyqtSignal()
    sig_show = pyqtSignal()
    sig_start = pyqtSignal(int, int)
    sig_region = pyqtSignal(int, int, int, int)
    sig_notify = pyqtSignal(str, bool)

    def __init__(self, app):
        super().__init__()
        self.app = app
        self.active = False
        self.overlay = SelectionOverlay()
        self._current_image = None
        self._frozen_image = None
        self._current_rect = None
        self._drawbar = None
        self.action_bar = ActionBar(
            self.copy_text, self.copy_screenshot, self.save_screenshot,
            self.google_lens, self.open_editor,
        )
        self.overlay.cancelled.connect(self.on_cancelled)
        self.selecting = False
        self.start = None
        self._mouse_down = False

        self.sig_snapshot.connect(self.on_snapshot)
        self.sig_full.connect(self.full_screen)
        self.sig_select.connect(self.select_region)
        self.sig_copy.connect(self.copy_text)
        self.sig_quit.connect(self.quit_app)
        self.sig_show.connect(self.overlay.show_overlay)
        self.sig_start.connect(self.overlay.set_start)
        self.sig_region.connect(self.on_region)
        self.sig_notify.connect(self.notify)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._poll_mouse)
        self.timer.start(16)

    def on_snapshot(self):
        print("[mini-ocr] Print Screen", flush=True)
        play_shutter()
        # Фиксируем экран в момент нажатия — до появления оверлея.
        # Иначе при выделении движущееся содержимое попадёт в кадр «живым».
        try:
            self._frozen_image = pyautogui.screenshot()
        except Exception as exc:
            self.sig_notify.emit(f"Ошибка захвата экрана: {exc}", False)
            return
        self.active = True
        self.action_bar.hide()
        self.start = None
        self.selecting = False
        self._mouse_down = False
        self.sig_show.emit()

    def select_region(self):
        """Пункт трея «Выделить область» — то же, что Print Screen."""
        self.on_snapshot()

    def full_screen(self):
        """Пункт трея «Скриншот всего экрана» — сразу захватить и показать панель."""
        print("[mini-ocr] скриншот всего экрана", flush=True)
        play_shutter()
        self.active = True
        self.action_bar.hide()
        try:
            self._current_image = pyautogui.screenshot()
        except Exception as exc:
            self.sig_notify.emit(f"Ошибка захвата: {exc}", False)
            return
        screen = QApplication.primaryScreen().availableGeometry()
        self.action_bar.show_near(
            screen.left(), screen.top(), screen.width(), screen.height()
        )

    def setup_tray(self):
        icon = QIcon(_ensure_icon())
        self.tray = QSystemTrayIcon(icon, self.app)
        self.tray.setToolTip("ScreenGrab-OCR — Print Screen для скриншота")

        menu = QMenu()
        act_full = menu.addAction("🖥️ Скриншот всего экрана")
        act_full.triggered.connect(self.sig_full.emit)
        act_select = menu.addAction("✂️ Выделить область (Print Screen)")
        act_select.triggered.connect(self.sig_select.emit)
        menu.addSeparator()
        act_quit = menu.addAction("❌ Выход (Ctrl+Alt+Q)")
        act_quit.triggered.connect(self.sig_quit.emit)

        self.tray.setContextMenu(menu)
        self.tray.show()
        self.tray.activated.connect(self._on_tray_activated)

    def _on_tray_activated(self, reason):
        if reason == QSystemTrayIcon.Trigger:  # одиночный клик
            self.select_region()

    def on_cancelled(self):
        self.active = False
        self.action_bar.hide()
        self.overlay.unlock()

    def _poll_mouse(self):
        if not self.overlay.isVisible():
            self.selecting = False
            self._mouse_down = False
            return

        if self.overlay.draw_mode:
            if win32api.GetAsyncKeyState(VK_ESCAPE) & 0x8000:
                self.cancel_drawing()
                time.sleep(0.15)
            return

        if self.overlay.locked:
            if win32api.GetAsyncKeyState(VK_ESCAPE) & 0x8000:
                self.on_cancelled()
                time.sleep(0.1)
                return
            if win32api.GetAsyncKeyState(win32con.VK_LBUTTON) & 0x8000:
                x, y = win32api.GetCursorPos()
                bar = self.action_bar.geometry()
                if not (bar.left() <= x <= bar.right() and bar.top() <= y <= bar.bottom()):
                    self.on_cancelled()
                    time.sleep(0.1)
            return

        if win32api.GetAsyncKeyState(VK_ESCAPE) & 0x8000:
            self.active = False
            self.overlay.hide_overlay()
            self.selecting = False
            self._mouse_down = False
            return

        left = win32api.GetAsyncKeyState(win32con.VK_LBUTTON) & 0x8000
        x, y = win32api.GetCursorPos()

        if left and not self._mouse_down:
            self._mouse_down = True
            self.selecting = True
            self.start = (x, y)
            self.sig_start.emit(x, y)
        elif not left and self._mouse_down and self.selecting:
            self._mouse_down = False
            rect = (
                min(self.start[0], x),
                min(self.start[1], y),
                abs(x - self.start[0]),
                abs(y - self.start[1]),
            )
            if rect[2] > 5 and rect[3] > 5:
                self.overlay.lock_region(*rect)
                self.sig_region.emit(*rect)
            else:
                self.active = False
                self.overlay.hide_overlay()
            return

        if self.selecting and self._mouse_down:
            self.overlay.set_end(x, y)

    def on_region(self, x, y, w, h):
        # Берём область из кадра, зафиксированного в момент Print Screen.
        # Оверлей больше не скрываем и не делает повторный screenshot —
        # иначе в результат попадёт то, что двигалось во время выделения.
        try:
            source = self._frozen_image
            if source is None:
                source = pyautogui.screenshot()
            self._current_image = source.crop((x, y, x + w, y + h))
            self._current_rect = (x, y, w, h)
        except Exception as exc:
            self.sig_notify.emit(f"Ошибка захвата: {exc}", False)
            return
        self.overlay.lock_region(x, y, w, h)
        self.action_bar.show_near(x, y, w, h)

    def open_editor(self):
        """Начать рисование прямо поверх зафиксированного кадра в оверлее."""
        if self._current_image is None or self._current_rect is None:
            return
        self.action_bar.hide()
        source = self._frozen_image or pyautogui.screenshot()
        x, y, w, h = self._current_rect
        region_qimage = pil_to_qimage(source.crop((x, y, x + w, y + h)))
        self._drawbar = DrawBar(
            self.overlay, self.finish_drawing, self.cancel_drawing
        )
        self.overlay.start_drawing(
            region_qimage, QRect(x, y, w, h),
            self.finish_drawing, self.cancel_drawing,
        )
        self._drawbar.show_at_top()

    def finish_drawing(self):
        """Применить рисунок и вернуться к панели действий."""
        qimg = self.overlay.result_image()
        if qimg is not None:
            self._current_image = qimage_to_pil(qimg)
        if self._drawbar:
            self._drawbar.hide()
            self._drawbar = None
        self.overlay.stop_drawing()
        rect = self._current_rect
        if rect:
            self.action_bar.show_near(*rect)
        self.sig_notify.emit("✓ Рисунок применён к скриншоту", True)

    def cancel_drawing(self):
        """Выйти из режима рисования без изменений."""
        if self._drawbar:
            self._drawbar.hide()
            self._drawbar = None
        self.overlay.stop_drawing()
        rect = self._current_rect
        if rect:
            self.action_bar.show_near(*rect)

    def _finish(self):
        self.active = False
        self.action_bar.hide()
        self.overlay.hide_overlay()

    def copy_text(self):
        image = self._current_image
        self._finish()
        if image is None:
            return
        try:
            text = self.recognize(image)
        except Exception as exc:
            self.sig_notify.emit(f"Ошибка OCR: {exc}", False)
            return
        if text:
            pyperclip.copy(text)
            preview = text.strip().replace("\n", " ")
            if len(preview) > 120:
                preview = preview[:120] + "…"
            self.sig_notify.emit(f"✓ Текст скопирован в буфер:\n{preview}", True)
        else:
            self.sig_notify.emit("Текст не распознан.", False)

    @staticmethod
    def _put_image_clipboard(image):
        """Положить изображение в буфер в нативном формате CF_DIB."""
        import win32clipboard
        # DIB хранит строки снизу вверх и каналы в порядке BGR.
        rgb = image.convert("RGB").transpose(Image.Transpose.FLIP_TOP_BOTTOM)
        r, g, b = rgb.split()
        image = Image.merge("RGB", (b, g, r))

        width, height = image.size
        row_size = ((width * 3 + 3) // 4) * 4
        image_data = image.tobytes()
        pixels = bytearray()
        for row in range(height):
            line = image_data[row * width * 3:(row + 1) * width * 3]
            pixels.extend(line)
            pixels.extend(b"\x00" * (row_size - len(line)))

        header = struct.pack(
            "<IiiHHIIiiII", 40, width, height, 1, 24, 0, len(pixels), 0, 0, 0, 0
        )
        win32clipboard.OpenClipboard()
        try:
            win32clipboard.EmptyClipboard()
            win32clipboard.SetClipboardData(
                win32con.CF_DIB, header + bytes(pixels)
            )
        finally:
            win32clipboard.CloseClipboard()

    def copy_screenshot(self):
        """Скопировать скриншот в буфер в нативном формате DIB (CF_DIB)."""
        image = self._current_image
        self._finish()
        if image is None:
            return
        try:
            self._put_image_clipboard(image)
            self.sig_notify.emit("✓ Скриншот скопирован в буфер обмена", True)
        except Exception as exc:
            self.sig_notify.emit(f"Ошибка копирования: {exc}", False)

    def google_lens(self):
        """Поиск по изображению через Google Lens (Protobuf API Chromium).

        Используем chrome_lens_py.LensAPI.search_image — тот же внутренний
        API, что и Lens overlay в Chrome. В отличие от загрузки через
        requests, ссылка остаётся валидной в браузере (проверено: результаты
        действительно находятся).
        """
        image = self._current_image
        self._finish()
        if image is None:
            return

        def run():
            try:
                import asyncio
                import webbrowser
                from chrome_lens_py import LensAPI

                async def search():
                    async with LensAPI() as api:
                        return await api.search_image(
                            image, mode="visual", ui_language="ru"
                        )

                result = asyncio.run(search())
                url = result.get("url", "")
                if not url:
                    raise RuntimeError("Google не вернул ссылку на результаты")
                webbrowser.open(url)
                self.sig_notify.emit(
                    "✓ Google Lens: результаты поиска открыты в браузере", True
                )
            except Exception as exc:
                self.sig_notify.emit(f"Ошибка поиска в Lens: {exc}", False)

        # Выносим сетевой вызов в поток, чтобы не блокировать GUI
        threading.Thread(target=run, daemon=True).start()

    def save_screenshot(self):
        image = self._current_image
        self._finish()
        if image is None:
            return
        stamp = time.strftime("%Y-%m-%d_%H-%M-%S")
        default = os.path.join(
            os.path.expanduser("~"), "Pictures", f"screen_{stamp}.png"
        )
        path, _ = QFileDialog.getSaveFileName(
            None, "Сохранить скриншот", default, "PNG Images (*.png)"
        )
        if not path:
            return
        try:
            image.save(path, "PNG")
            self.sig_notify.emit(f"✓ Скриншот сохранён:\n{path}", True)
        except Exception as exc:
            self.sig_notify.emit(f"Ошибка сохранения: {exc}", False)

    @staticmethod
    def recognize(image):
        gray = ImageOps.grayscale(image)
        if min(gray.size) < 1200:
            scale = 1200 / min(gray.size)
            gray = gray.resize(
                (int(gray.width * scale), int(gray.height * scale)), Image.LANCZOS
            )
        gray = ImageEnhance.Contrast(gray).enhance(1.5)
        return pytesseract.image_to_string(gray, lang=LANG).strip()

    def notify(self, text, ok=True):
        self.toast = Toast(text, ok=ok)
        self.toast.show()
        QTimer.singleShot(4500, self.toast.close)

    def quit_app(self):
        """Полностью завершить процесс, включая фоновые потоки.

        Обычный app.quit() оставляет висящий Win32-поток(GetMessage),
        из-за чего процесс остаётся в диспетчере задач и мешает
        переустановке. os._exit убивает всё гарантированно.
        """
        try:
            self.tray.hide()
        except Exception:
            pass
        try:
            self.overlay.close()
            self.action_bar.close()
        except Exception:
            pass
        os._exit(0)


_MUTEX_NAME = "ScreenGrabOCR_SingleInstance_Mutex_v2"
_SINGLE_INSTANCE_MUTEX = None   # держим handle, иначе ядро удалит mutex


def _acquire_single_instance():
    """Вернуть True, если это первый экземпляр; иначе False."""
    global _SINGLE_INSTANCE_MUTEX
    _SINGLE_INSTANCE_MUTEX = win32event.CreateMutex(None, False, _MUTEX_NAME)
    if _SINGLE_INSTANCE_MUTEX is None:
        return True
    last_error = win32api.GetLastError()
    # ERROR_ALREADY_EXISTS (183) — уже запущен другой экземпляр
    return last_error != 183


def main():
    if not _acquire_single_instance():
        print("[mini-ocr] уже запущен — выход", flush=True)
        return
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    controller = Controller(app)
    controller.setup_tray()
    hook = KeyboardHookThread(controller)
    hook.start()

    print(
        "Mini OCR запущен. Иконка в трее: ПКМ — меню, ЛКМ — выделить область.\n"
        "Print Screen -> выделить область -> выбрать действие.\n"
        "Ctrl+C — скопировать текст, Ctrl+Alt+Q — выход.",
        flush=True,
    )
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
