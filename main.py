"""ScreenGrab-OCR — захват скриншота и распознавание текста через Tesseract."""

import os
import sys
import time

import pyautogui
import pyperclip
import pytesseract
from PIL import Image, ImageEnhance, ImageGrab, ImageOps
from PyQt5.QtCore import Qt, QRect, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QPainter, QPen
from PyQt5.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QGridLayout,
    QLabel,
    QMainWindow,
    QPlainTextEdit,
    QPushButton,
    QWidget,
    QStyle,
)

# Установщик UB-Mannheim не всегда добавляет tesseract в PATH.
_TESSERACT_WIN = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
if sys.platform == "win32" and os.path.exists(_TESSERACT_WIN):
    pytesseract.pytesseract.tesseract_cmd = _TESSERACT_WIN

# Языковые данные (rus) лежат рядом со скриптом — так не нужны права администратора.
_TESSDATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tessdata")
if os.path.isdir(_TESSDATA):
    os.environ["TESSDATA_PREFIX"] = _TESSDATA

IMAGE_FILTER = "Изображения (*.png *.jpg *.jpeg *.bmp *.tif *.tiff);;Все файлы (*)"


class RegionOverlay(QWidget):
    """Полупрозрачный полноэкранный слой для выбора области захвата."""

    regionSelected = pyqtSignal(QRect)

    def __init__(self):
        super().__init__()
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setWindowState(Qt.WindowFullScreen)
        self.setWindowOpacity(0.35)
        self.setCursor(Qt.CrossCursor)
        self.start = None
        self.end = None

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(20, 24, 32))
        if self.start and self.end:
            rect = QRect(self.start, self.end).normalized()
            painter.setPen(QPen(QColor(75, 200, 130), 2, Qt.DashLine))
            painter.drawRect(rect)
            painter.fillRect(rect, QColor(255, 255, 255, 45))

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.start = event.pos()
            self.end = self.start
            self.update()

    def mouseMoveEvent(self, event):
        if self.start is not None:
            self.end = event.pos()
            self.update()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.start is not None:
            rect = QRect(self.start, event.pos()).normalized()
            self.close()
            if rect.width() > 5 and rect.height() > 5:
                self.regionSelected.emit(rect)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.close()


class App(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("ScreenGrab-OCR")
        self.setWindowIcon(self.style().standardIcon(QStyle.SP_DesktopIcon))
        self.setMinimumSize(700, 520)
        self._last_image = None
        self._overlay = None
        self._busy = False
        self.init_ui()

    def init_ui(self):
        root = QWidget()
        self.setCentralWidget(root)
        grid = QGridLayout(root)
        grid.setContentsMargins(16, 14, 16, 14)
        grid.setSpacing(10)

        self.setStyleSheet(
            """
            QMainWindow, QWidget { background: #1e2229; color: #e6e9ef; }
            QLabel { color: #cfd6e4; }
            QPushButton {
                background: #2d6cdf; color: white; border: none;
                border-radius: 6px; padding: 9px 12px; font-weight: 600;
            }
            QPushButton:hover { background: #3a7bef; }
            QPushButton:pressed { background: #245bbd; }
            QPushButton:disabled { background: #4a4f58; color: #9aa1ad; }
            QComboBox {
                background: #2b313b; color: #e6e9ef; border: 1px solid #3c4450;
                border-radius: 5px; padding: 5px 8px;
            }
            QPlainTextEdit {
                background: #141820; color: #d7e2f0; border: 1px solid #363e4a;
                border-radius: 6px; font-family: Consolas, 'Courier New', monospace;
                font-size: 12px; padding: 8px;
            }
            """
        )

        title = QLabel("ScreenGrab-OCR")
        font = QFont()
        font.setPointSize(17)
        font.setBold(True)
        title.setFont(font)
        grid.addWidget(title, 0, 0, 1, 2)

        self.status = QLabel("Готово. Выберите способ получения изображения.")
        self.status.setWordWrap(True)
        grid.addWidget(self.status, 1, 0, 1, 2)

        self.btn_full = QPushButton("📷  Весь экран")
        self.btn_full.clicked.connect(self.capture_full)
        grid.addWidget(self.btn_full, 2, 0)

        self.btn_region = QPushButton("✂️  Выделить область")
        self.btn_region.clicked.connect(self.capture_region)
        grid.addWidget(self.btn_region, 2, 1)

        self.btn_file = QPushButton("📁  Открыть файл")
        self.btn_file.clicked.connect(self.load_file)
        grid.addWidget(self.btn_file, 3, 0)

        self.btn_clip = QPushButton("📋  Из буфера обмена")
        self.btn_clip.clicked.connect(self.load_clipboard)
        grid.addWidget(self.btn_clip, 3, 1)

        lang_label = QLabel("Язык распознавания:")
        grid.addWidget(lang_label, 4, 0)
        self.combo_lang = QComboBox()
        self.combo_lang.addItems(["rus+eng", "eng", "rus", "eng+rus"])
        grid.addWidget(self.combo_lang, 4, 1)

        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setPlaceholderText("Здесь появится распознанный текст…")
        grid.addWidget(self.text, 5, 0, 1, 2)

        self.btn_copy = QPushButton("Скопировать результат")
        self.btn_copy.clicked.connect(self.copy_result)
        grid.addWidget(self.btn_copy, 6, 0)

        self.btn_clear = QPushButton("Очистить")
        self.btn_clear.clicked.connect(self.clear)
        grid.addWidget(self.btn_clear, 6, 1)

        grid.setRowStretch(5, 1)

    # ---------- получение изображения ----------

    def _set_busy(self, busy):
        self._busy = busy
        for btn in (self.btn_full, self.btn_region, self.btn_file, self.btn_clip):
            btn.setEnabled(not busy)

    def capture_full(self):
        self.hide()
        time.sleep(0.25)
        try:
            image = pyautogui.screenshot()
        except Exception as exc:
            self.show()
            self.status.setText(f"Ошибка захвата экрана: {exc}")
            return
        self.show()
        self._process(image)

    def capture_region(self):
        self.hide()
        time.sleep(0.25)
        self._overlay = RegionOverlay()
        self._overlay.regionSelected.connect(self._on_region)
        self._overlay.showFullScreen()

    def _on_region(self, rect):
        time.sleep(0.2)
        try:
            image = pyautogui.screenshot(region=(rect.x(), rect.y(), rect.width(), rect.height()))
        except Exception as exc:
            self.show()
            self.status.setText(f"Ошибка захвата области: {exc}")
            return
        self.show()
        self._overlay = None
        self._process(image)

    def load_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Выберите изображение", "", IMAGE_FILTER)
        if not path:
            return
        try:
            image = Image.open(path)
            image.load()
        except Exception as exc:
            self.status.setText(f"Не удалось открыть файл: {exc}")
            return
        self._process(image)

    def load_clipboard(self):
        image = ImageGrab.grabclipboard()
        if not isinstance(image, Image.Image):
            self.status.setText("В буфере обмена нет изображения.")
            return
        self._process(image)

    # ---------- OCR ----------

    def _process(self, image):
        if image.mode != "RGB":
            image = image.convert("RGB")
        self._last_image = image.copy()
        self._set_busy(True)
        self.status.setText("Распознавание…")
        self.text.setPlainText("")
        QApplication.processEvents()

        t0 = time.perf_counter()
        try:
            prepared = self._prepare(image)
            lang = self.combo_lang.currentText()
            result = pytesseract.image_to_string(prepared, lang=lang)
            stats = self._confidence(prepared, lang)
        except Exception as exc:
            self._set_busy(False)
            self.status.setText(f"Ошибка OCR: {exc}")
            self.text.setPlainText("")
            return

        elapsed = time.perf_counter() - t0
        self.text.setPlainText(result.strip())
        self._set_busy(False)
        self.status.setText(
            f"Готово за {elapsed:.2f} с · {stats} · символов: {len(result.strip())}"
        )
        if result.strip():
            pyperclip.copy(result.strip())

    @staticmethod
    def _prepare(image):
        """Предобработка повышает качество OCR на скриншотах."""
        gray = ImageOps.grayscale(image)
        if min(gray.size) < 1200:
            scale = 1200 / min(gray.size)
            gray = gray.resize(
                (int(gray.width * scale), int(gray.height * scale)), Image.LANCZOS
            )
        gray = ImageEnhance.Contrast(gray).enhance(1.5)
        return gray

    @staticmethod
    def _confidence(image, lang):
        try:
            data = pytesseract.image_to_data(image, lang=lang, output_type=pytesseract.Output.DICT)
            confs = [int(c) for c in data.get("conf", []) if str(c).lstrip("-").isdigit()]
            confs = [c for c in confs if c > 0]
            if not confs:
                return "слов не найдено"
            good = sum(1 for c in confs if c >= 60)
            return f"слов: {good}/{len(confs)}, средняя уверенность: {sum(confs)//len(confs)}%"
        except Exception:
            return "оценка недоступна"

    def copy_result(self):
        text = self.text.toPlainText().strip()
        if not text:
            self.status.setText("Нечего копировать — сначала распознайте текст.")
            return
        pyperclip.copy(text)
        self.status.setText("Результат скопирован в буфер обмена.")

    def clear(self):
        self.text.clear()
        self._last_image = None
        self.status.setText("Готово. Выберите способ получения изображения.")


def main():
    app = QApplication(sys.argv)
    w = App()
    w.show()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
