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
from ctypes import wintypes

import pyautogui
import pyperclip
import pytesseract
from PIL import Image, ImageEnhance, ImageOps
from PyQt5.QtCore import Qt, QTimer, pyqtSignal, QObject
from PyQt5.QtGui import QIcon
from PyQt5.QtWidgets import (
    QApplication, QLabel, QVBoxLayout, QWidget, QFileDialog,
    QSystemTrayIcon, QMenu,
)

from editor_overlay import SelectionEditorOverlay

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
                        if self.controller.active and not self.controller.is_editing_text():
                            shift = win32api.GetAsyncKeyState(win32con.VK_SHIFT) & 0x8000
                            if not shift:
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


class Controller(QObject):
    """Связывает системный хук и Qt-оверлей с редактором."""

    sig_snapshot = pyqtSignal()
    sig_full = pyqtSignal()
    sig_select = pyqtSignal()
    sig_copy = pyqtSignal()
    sig_quit = pyqtSignal()
    sig_notify = pyqtSignal(str, bool)

    def __init__(self, app):
        super().__init__()
        self.app = app
        self.active = False
        self.overlay = SelectionEditorOverlay()
        self.overlay.actionCopyText.connect(self.copy_text)
        self.overlay.actionCopyShot.connect(self.copy_screenshot)
        self.overlay.actionSaveShot.connect(self.save_screenshot)
        self.overlay.actionLens.connect(self.google_lens)
        self.overlay.cancelled.connect(self.on_cancelled)

        self.sig_snapshot.connect(self.on_snapshot)
        self.sig_full.connect(self.full_screen)
        self.sig_select.connect(self.select_region)
        self.sig_copy.connect(self.copy_text)
        self.sig_quit.connect(self.quit_app)
        self.sig_notify.connect(self.notify)

    def is_editing_text(self) -> bool:
        return self.overlay.is_editing_text()

    def on_snapshot(self):
        print("[mini-ocr] Print Screen", flush=True)
        play_shutter()
        # Фиксируем экран в момент нажатия — до появления оверлея.
        try:
            frozen = pyautogui.screenshot()
        except Exception as exc:
            self.sig_notify.emit(f"Ошибка захвата экрана: {exc}", False)
            return
        self.active = True
        self.overlay.show_with_image(frozen)

    def select_region(self):
        """Пункт трея «Выделить область» — то же, что Print Screen."""
        self.on_snapshot()

    def full_screen(self):
        """Пункт трея «Скриншот всего экрана» — сразу открыть редактор на весь экран."""
        print("[mini-ocr] скриншот всего экрана", flush=True)
        play_shutter()
        try:
            frozen = pyautogui.screenshot()
        except Exception as exc:
            self.sig_notify.emit(f"Ошибка захвата: {exc}", False)
            return
        self.active = True
        screen = QApplication.primaryScreen().geometry()
        self.overlay.show_with_image(frozen, initial_rect=screen)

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

    def _finish(self):
        self.active = False
        self.overlay.hide_overlay()

    def copy_text(self):
        # Для OCR берём чистую область без нарисованных пометок
        image = self.overlay.get_cropped_image(include_annotations=False)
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
        """Скопировать скриншот (с рисунками) в буфер в нативном формате DIB (CF_DIB)."""
        image = self.overlay.get_cropped_image(include_annotations=True)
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
        image = self.overlay.get_cropped_image(include_annotations=True)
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
        image = self.overlay.get_cropped_image(include_annotations=True)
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
