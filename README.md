# ScreenGrab-OCR

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Platform](https://img.shields.io/badge/platform-Windows-blue.svg)](#)

**Десктопная утилита для Windows**: скриншот области экрана, распознавание текста (OCR), поиск по изображению через Google Lens и копирование в буфер обмена. Работает в фоне с иконкой в системном трее.

## Возможности

- 📸 **Print Screen** — глобальный перехват клавиши, **мгновенная фиксация кадра** (движущееся содержимое не попадёт в результат), оверлей с выбором области мышью и звуком затвора
- 🎨 **Редактор поверх выделения** — панели в стиле Lightshot вокруг выделенной области: карандаш, линия, стрелка, прямоугольник, маркер, текст, палитра цветов, отмена (`Ctrl+Z`), изменение толщины колесом мыши, перемещение и ресайз рамки за 8 маркеров
- 📋 **Скопировать текст** — OCR через Tesseract (русский + английский) с предобработкой изображения
- 🖼️ **Скопировать скриншот** — изображение (с нарисованными пометками) в буфер в нативном формате Windows `CF_DIB`
- 💾 **Сохранить скриншот** — PNG (с пометками) в папку «Изображения» или в выбранный путь
- 🔍 **Поиск в Гугл** — поиск по картинке через внутренний Protobuf API Chrome Lens (`chrome-lens-py`)
- 🖥️ Иконка в трее: скриншот всего экрана, выделение области, выход
- ⌨️ Горячие клавиши: `Print Screen`, `Ctrl+C` (текст), `Ctrl+Shift+C` (скриншот), `Ctrl+S` (сохранить), `Ctrl+Z` (отмена), `Esc`, `Ctrl+Alt+Q`
- 🛡️ Защита от дублей (Win32 mutex), корректный выход без «висящих» процессов
- 🔇 Системный Snipping Tool не перехватывает Print Screen

## Быстрый старт

Скачайте установщик из раздела [Releases](../../releases) и запустите его. Программа установится в `C:\Program Files\ScreenGrabOCR`, добавится в автозапуск. Tesseract OCR с русским языком уже включён в установщик — ничего额外 ставить не нужно.

После установки иконка появится в трее. Нажмите **Print Screen**, выделите область — под ней появится панель с четырьмя кнопками.

## Как это работает

| Этап | Детали |
|---|---|
| Перехват клавиш | Низкоуровневый хук `WH_KEYBOARD_LL` (Win32) — стабильнее `RegisterHotKey` |
| Выделение | Полноэкранный Qt-оверлей, опрос мыши через `GetAsyncKeyState`; кадр фиксируется в момент нажатия, область вырезается из него |
| OCR | `pytesseract` + Tesseract 5 (`rus+eng`), grayscale/масштаб/контраст |
| Буфер | Нативный `CF_DIB` — картинка корректно вставляется в Paint, Word, Telegram |
| Поиск по картинке | `chrome_lens_py.LensAPI.search_image()` — Protobuf endpoint Chrome Lens, ссылка не отвергается Google |
| Звук | Собственный сгенерированный WAV затвора (`shutter.wav`) |

> Важно: ранние попытки загружать изображение через `requests` (`v3/upload`, `uploadbyurl`, data URI) давали ссылки, которые Google отвергал («запрос больше не действителен»), поскольку `vsrid` привязан к cookie-сессии. Protobuf API Chrome Lens формирует валидную сессию.

## Установка из исходников

1. Tesseract OCR уже лежит в репозитории в папке `tessdata` (языки `rus`, `eng`, `osd`). Для запуска из исходников нужен `tesseract.exe` — либо возьмите его из готового установщика, либо поставьте:
   ```powershell
   winget install --id UB-Mannheim.TesseractOCR
   ```
   Программа сначала ищет `tesseract.exe` рядом с собой, затем в `C:\Program Files\Tesseract-OCR`.

2. Зависимости:
   ```powershell
   python -m pip install -r requirements.txt
   ```
   `chrome-lens-py` ставится из GitHub (в PyPI-релизе отсутствует метод `search_image`).

3. Запуск:
   ```powershell
   python mini_ocr.py
   ```

## Сборка

```powershell
python -m PyInstaller --noconfirm --clean --onefile --noconsole --icon app.ico --name ScreenGrabOCR mini_ocr.py
copy app.ico dist\ & copy shutter.wav dist\ & xcopy /E /I /Y tessdata dist\tessdata
"C:\Program Files (x86)\Inno Setup 6\ISCC.exe" installer\setup.iss
```

Скрипт установщика — [`installer/setup.iss`](installer/setup.iss): Program Files, автозапуск, ярлыки в меню «Пуск». **Tesseract OCR и языковые данные включены в установщик** — внешние winget/интернет не требуются. Программа ищет `tesseract.exe` рядом с собой, затем в системной папке.

## Структура

```
mini_ocr.py          основная программа (трей, хук клавиш, OCR, Lens)
editor_overlay.py    оверлей выделения и редактор в стиле Lightshot
main.py              альтернативное GUI-окно (PyQt5)
requirements.txt     зависимости
tessdata/            языковые данные Tesseract
app.ico              иконка (белая, для трея)
shutter.wav          звук затвора (создаётся автоматически)
installer/setup.iss  скрипт Inno Setup
```

## Ограничения

- Только Windows (используются Win32 API).
- Качество OCR зависит от DPI: рекомендуется ≥ 300 DPI.
- Поиск в Гугл требует интернета; Google может показывать капчу при частых запросах.

## Лицензия

MIT. Сделано для личного пользования; использование Google Lens должно соответствовать условиям сервиса Google.
