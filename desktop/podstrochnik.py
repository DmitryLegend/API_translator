#!/usr/bin/env python3
"""Подстрочник — перевод того, что сейчас на экране компьютера.

Отдельное приложение, а не порт мобильного: там захват экрана делает
Android, здесь — mss, и он берёт весь экран целиком, как и просили.
Дальше ровно та же цепочка: распознавание, отсев мусора, стабилизация,
DeepL, оверлей поверх.

Одна программа, плюс модуль с общей логикой (podstrochnik_core.py).
Настройки — ~/.config/podstrochnik.json.

Сборка: .github/workflows/release.yml
"""

import json
import os
import queue
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from podstrochnik_core import (
    ALLOWED_PUNCT,
    LINE_TTL_MS,
    MAX_LINES,
    MIN_BOX_PX,
    SAME_PLACE,
    SCAN_MS,
    STABLE_SCANS,
    TARGET_LANG,
    box_overlap,
    edit_distance_within,
    is_russian,
    looks_like_text,
    normalize,
    retry_delay_ms,
    same_place,
)

import mss
from PySide6.QtCore import Qt, QTimer, Signal, QObject, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QFont, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

# --- Настройки конвейера -----------------------------------------------------
# Значения те же, что в мобильном приложении, и по той же причине: мусор от
# сжатия видео держится на экране ровно столько, сколько длится кадр, и
# проходит проверку дважды, но не трижды. Меньше — начинаются выдуманные
# строки, больше — ощутимая задержка.

DEEPL_URL = "https://api-free.deepl.com/v2/translate"
HOTKEY = "F8"

CONFIG = Path(
    os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")
) / "podstrochnik.json"
LOG = CONFIG.with_suffix(".log")

# Material You (тёмная схема): те же роли цветов, что в Android-панели.
MATERIAL_DARK = """
QWidget { background: #141218; color: #E6E1E5;
          font-family: 'Segoe UI', 'Inter', sans-serif; }
QFrame#card { background: #1D1B20; border: 1px solid #49454F;
              border-radius: 22px; }
QFrame#bar { background: #49454F; border-radius: 3px; max-height: 6px; }
QFrame#dot { background: #938F99; border-radius: 6px;
             min-width: 12px; max-width: 12px; min-height: 12px; max-height: 12px; }
QFrame#dot[running="true"] { background: #A8DAB5; }
QLabel#title { color: #F5EFF7; font-size: 25px; font-weight: 600; }
QLabel#subtitle, QLabel#hint { color: #CAC4D0; font-size: 12px; }
QLabel#status { color: #E6E1E5; font-size: 13px; }
QPushButton { background: #4F378B; color: #EADDFF; border-radius: 20px;
              padding: 9px 20px; font-size: 13px; font-weight: 600; }
QPushButton:hover { background: #5E459E; }
QPushButton:pressed { background: #6750A4; }
QPushButton#secondary { background: #2B2930; color: #D0BCFF;
                        border: 1px solid #49454F; }
QPushButton#secondary:hover { background: #36333D; }
QPushButton#quit { background: transparent; color: #F2B8B5;
                   border: 1px solid #49454F; }
QPushButton#quit:hover { background: #2B2930; }
QLineEdit { background: #2B2930; color: #E6E1E5; border: 1px solid #49454F;
            border-radius: 12px; padding: 8px 12px; font-size: 13px; }
QLineEdit:focus { border: 2px solid #D0BCFF; }
QDialog { background: #1D1B20; border-radius: 22px; }
"""


def app_icon() -> QIcon:
    """Иконка рисуется кодом: в onefile внешний файл не нужен."""
    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#6750A4"))
    p.drawRoundedRect(2, 2, 60, 60, 16, 16)
    p.setPen(QPen(QColor("#EADDFF"), 4))
    p.drawLine(16, 24, 34, 24)
    p.drawLine(16, 34, 30, 34)
    p.drawLine(40, 18, 40, 46)
    p.drawLine(40, 46, 50, 38)
    p.end()
    return QIcon(pix)


def log_line(level: str, text: str) -> None:
    """При --noconsole вывод не виден — пишем шаги загрузки и ошибки в файл."""
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a", encoding="utf-8") as f:
            f.write(
                f"{time.strftime('%Y-%m-%d %H:%M:%S')} [{level}] {text.rstrip()}\n"
            )
    except OSError:
        pass


def log_info(text: str) -> None:
    log_line("INFO", text)


def log_error(text: str) -> None:
    log_line("ERROR", text)


def splash_text(text: str) -> None:
    """Меняем подпись на картинке загрузки PyInstaller, если она активна."""
    try:
        import pyi_splash

        pyi_splash.update_text(text)
    except (ImportError, AttributeError):
        pass


def splash_close() -> None:
    """Без этого сплэш остаётся поверх готового окна."""
    try:
        import pyi_splash

        pyi_splash.close()
    except (ImportError, AttributeError):
        pass


# --- Настройки ---------------------------------------------------------------


@dataclass
class Config:
    deepl_key: str = ""
    # Зеркало меняется одной строкой в конфиге, если DeepL недоступен.
    # Pro-ключ ходит на api.deepl.com и в заголовке, а не в теле.
    deepl_url: str = DEEPL_URL
    use_auth_header: bool = False

    @property
    def path(self) -> Path:
        return CONFIG

    def load(self) -> "Config":
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return self
        self.deepl_key = raw.get("deepl_key", self.deepl_key)
        self.deepl_url = raw.get("deepl_url", self.deepl_url)
        self.use_auth_header = bool(raw.get("use_auth_header", False))
        return self

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(
                {
                    "deepl_key": self.deepl_key,
                    "deepl_url": self.deepl_url,
                    "use_auth_header": self.use_auth_header,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )


# --- DeepL -------------------------------------------------------------------


@dataclass
class Reply:
    text: str
    ok: bool
    detail: str = ""
    # Список переводов: склеивать в строку и потом резать по \n нельзя —
    # перевод одной строки сам может содержать перенос.
    texts: list[str] = field(default_factory=list)


def deep_l(cfg: Config, chunks: list[str]) -> Reply:
    """Переводит список строк одним запросом.

    Состояние по нему держится честно, а не в сообщении, потому что с телефона
    логи не достать, а «ничего не переводится» одинаково выглядит и при сети,
    и при пустом распознавании.
    """
    payload = {
        "target_lang": TARGET_LANG,
        "text": chunks,
        "split_sentences": "0",
    }
    headers = {"Content-Type": "application/json"}
    if cfg.use_auth_header:
        headers["Authorization"] = f"DeepL-Auth-Key {cfg.deepl_key}"
    else:
        payload["auth_key"] = cfg.deepl_key
    req = urllib.request.Request(
        cfg.deepl_url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            detail = e.read().decode("utf-8", "replace")[:300]
        finally:
            e.close()
        return Reply("", False, f"DeepL вернул {e.code}: {detail}")
    except Exception as e:
        return Reply("", False, f"сеть не ответила: {e}")

    out = [t.get("text", "") for t in data.get("translations", [])]
    if len(out) != len(chunks):
        return Reply(
            "", False, f"ответ на {len(chunks)} строк, а пришло {len(out)}"
        )
    return Reply("\n".join(out), True, texts=out)


# --- Распознавание -----------------------------------------------------------


class Recognizer:
    """Обёртка над RapidOCR.

    Модель качается при первом запуске и дальше лежит на диске, интернет
    нужен только один раз.
    """

    def __init__(self) -> None:
        from rapidocr_onnxruntime import RapidOCR

        self.ocr = RapidOCR()

    def read(self, image) -> list[tuple[tuple[int, int, int, int], str, float]]:
        """Возвращает (рамка, текст, уверенность).

        RapidOCR отдаёт пару (строки, замеры времени), а не сам список.
        Цикл по этой паре клал в распаковку трёх переменных весь список
        блоков — отсюда «too many values to unpack». Берём только первое.
        """
        raw = self.ocr(image)
        if isinstance(raw, tuple):
            raw = raw[0]
        if raw is None:
            return []
        # Новый пакет rapidocr отдаёт объект с полями вместо списка троек.
        if hasattr(raw, "boxes"):
            detections = list(zip(raw.boxes, raw.txts, raw.scores))
        else:
            detections = raw

        out = []
        for det in detections:
            box, text, score = det[0], det[1], float(det[2])
            if score < 0.5:
                continue
            xs = [int(p[0]) for p in box]
            ys = [int(p[1]) for p in box]
            out.append(((min(xs), min(ys), max(xs), max(ys)), text, score))
        return out

# --- Конвейер ----------------------------------------------------------------


@dataclass
class Line:
    key: str
    src: str
    box: tuple
    translation: str | None = None
    seen: int = 0
    last_seen: float = 0.0
    tries: int = 0
    next_try: float = 0.0


@dataclass
class Item:
    box: tuple
    text: str
    size: float
    seen: int = field(default=0)


class Pipeline:
    """Захват, распознавание, стабилизация, перевод — по одному потоку.

    Ровно как в мобильном приложении: пока заняты, следующий кадр не берётся.
    Никакого пула потоков и синхронизации.
    """

    def __init__(self, cfg: Config, out: "queue.Queue[tuple[str, object]]") -> None:
        self.cfg = cfg
        self.out = out
        self.lines: list[Line] = []
        self.running = False
        self.thread: threading.Thread | None = None
        self.recognizer: Recognizer | None = None
        self.mss = None
        self.errors = 0
        self._gen = 0

    def start(self) -> None:
        if self.running:
            return
        self.running = True
        self._gen += 1
        gen = self._gen
        self.thread = threading.Thread(target=self._loop, args=(gen,), daemon=True)
        self.thread.start()

    def stop(self) -> None:
        # Номер поколения не даёт старому потоку (он мог ещё спать после stop)
        # продолжить кадры рядом с новым после быстрого «стоп — старт».
        self.running = False
        self._gen += 1

    def _fail(self, gen: int, text: str) -> None:
        if self._gen == gen:
            self.running = False
            self.out.put(("status", text))

    def _loop(self, gen: int) -> None:
        self.out.put(("status", "захват экрана, первый запуск может занять время"))
        try:
            self.recognizer = Recognizer()
        except Exception as e:  # noqa: BLE001 — на экране это просто текст
            self._fail(gen, f"распознавание не запустилось: {e}")
            return
        try:
            self.mss = mss.mss()
        except Exception as e:  # noqa: BLE001
            self._fail(gen, f"захват экрана недоступен: {e}")
            return

        while self.running and self._gen == gen:
            started = time.monotonic()
            try:
                self._frame()
            except Exception as e:  # noqa: BLE001
                self.errors += 1
                self.out.put(("status", f"сбой в конвейере: {e}"))
            if self._gen != gen:
                break
            delay = SCAN_MS / 1000 - (time.monotonic() - started)
            if delay > 0:
                time.sleep(delay)

    def _frame(self) -> None:
        now = time.monotonic() * 1000
        mon = self.mss.monitors[1]
        shot = np_array(self.mss.grab(mon))
        readings = self.recognizer.read(shot)

        found: list[Line] = []
        garbage = 0
        for box, src, _score in readings:
            src = src.strip()
            if not src or len(src) > 400:
                continue
            if box[2] - box[0] < MIN_BOX_PX or box[3] - box[1] < MIN_BOX_PX:
                continue
            if not looks_like_text(src):
                garbage += 1
                continue
            # Уже на русском переводить нечего. Язык определяем по
            # алфавиту: RapidOCR, в отличие от ML Kit, язык не отдаёт.
            if is_russian(src):
                continue

            key = normalize(src)
            line = self._find(key, box)
            if line is None:
                line = Line(key, src, box)
                self.lines.append(line)
            if line in found:
                continue
            line.seen += 1
            line.last_seen = now
            found.append(line)

        self.lines = [l for l in self.lines if now - l.last_seen <= LINE_TTL_MS]
        if len(self.lines) > MAX_LINES:
            self.lines = self.lines[-MAX_LINES:]

        # >=, а не ==: строка, пережившая сбой сети, должна получить повтор,
        # а не выпасть из очереди навсегда; паузу задаёт next_try.
        todo = [
            l for l in found
            if l.translation is None
            and l.seen >= STABLE_SCANS
            and now >= l.next_try
        ]
        if todo:
            # Склеиваем в один запрос: строк на экране мало, а лимит DeepL
            # считается по запросам.
            reply = deep_l(self.cfg, [l.src for l in todo])
            if reply.ok and len(reply.texts) == len(todo):
                for line, text in zip(todo, reply.texts):
                    line.translation = text
            else:
                self.errors += 1
                detail = (
                    reply.detail
                    if not reply.ok
                    else f"DeepL вернул {len(reply.texts)} строк на {len(todo)}"
                )
                self.out.put(("status", detail))
                for line in todo:
                    line.tries += 1
                    line.next_try = now + retry_delay_ms(line.tries)

        items = []
        for line in found:
            if not line.translation:
                continue
            if any(same_place(i.box, line.box) for i in items):
                continue
            rows = line.src.count("\n") + 1
            items.append(
                Item(
                    box=line.box,
                    text=line.translation,
                    size=(line.box[3] - line.box[1]) / rows,
                )
            )

        self.out.put(
            (
                "items",
                (
                    items,
                    f"найдено={len(found)} показано={len(items)} "
                    f"в очереди={len(todo)} мусор={garbage} ошибок сети={self.errors}",
                ),
            )
        )

    def _find(self, key: str, box: tuple) -> Line | None:
        for line in self.lines:
            if not same_place(line.box, box):
                continue
            if line.key == key or edit_distance_within(key, line.key, 2):
                return line
        return None


def np_array(shot):
    """mss отдаёт наш собственный буфер, numpy нужен чтобы распознаватель его съел."""
    import numpy as np

    return np.frombuffer(shot.raw, dtype=np.uint8).reshape(shot.height, shot.width, 4)


# --- Оверлей -----------------------------------------------------------------


class Overlay(QWidget):
    """Прозрачное окно поверх всего, что переводим.

    Идёт по всему экрану, а не по окну видео: так и просили, и тогда не надо
    угадывать, в каком окне идёт фильм.
    """

    def __init__(self) -> None:
        super().__init__(None)
        self.items: list[Item] = []
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowTransparentForInput
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def show_full(self) -> None:
        screen = QApplication.primaryScreen()
        self.setGeometry(screen.geometry())
        self.raise_()
        self.show()

    def set_items(self, items: list[Item]) -> None:
        self.items = items
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802 — так зовётся метод Qt
        p = QPainter(self)
        for item in self.items:
            left, top, right, bottom = item.box
            p.fillRect(left, top, right - left, bottom - top, QColor(0, 0, 0, 170))
            font = QFont()
            font.setPixelSize(max(12, int(item.size)))
            p.setFont(font)
            p.setPen(QPen(QColor("white")))
            p.drawText(
                left + 2,
                top + 2,
                right - left - 4,
                bottom - top - 4,
                int(Qt.AlignmentFlag.AlignLeft) | int(Qt.AlignmentFlag.AlignVCenter),
                item.text,
            )


# --- Окно управления ---------------------------------------------------------


class Bridge(QObject):
    """Передача из рабочего потока в графический.

    Qt трогать из чужого потока нельзя, а из конвейера напрямую не выйдет.
    """

    items = Signal(object, str)
    status = Signal(str)


class KeyDialog(QDialog):
    """Свой диалог вместо системного — выглядит как часть приложения."""

    def __init__(self, parent: QWidget, cfg: Config) -> None:
        super().__init__(parent)
        self.setWindowTitle("Ключ DeepL")
        self.setWindowIcon(app_icon())
        self.setFixedWidth(390)

        title = QLabel("Ключ DeepL")
        title.setObjectName("title")
        hint = QLabel("Сохранится в " + str(cfg.path))
        hint.setObjectName("hint")
        hint.setWordWrap(True)

        self.edit = QLineEdit(cfg.deepl_key)
        self.edit.setPlaceholderText("Вставьте ключ…")
        self.edit.returnPressed.connect(self.accept)

        cancel = QPushButton("Отмена")
        cancel.setObjectName("secondary")
        save = QPushButton("Сохранить")
        cancel.clicked.connect(self.reject)
        save.clicked.connect(self.accept)

        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(cancel)
        row.addWidget(save)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 24, 26, 24)
        layout.setSpacing(14)
        layout.addWidget(title)
        layout.addWidget(hint)
        layout.addWidget(self.edit)
        layout.addLayout(row)

    def value(self) -> str:
        return self.edit.text().strip()


class Panel(QWidget):
    def __init__(self, cfg: Config) -> None:
        super().__init__()
        self.cfg = cfg
        self.setWindowTitle("Подстрочник")
        self.setWindowIcon(app_icon())
        self.setFixedWidth(430)

        title = QLabel("Подстрочник")
        title.setObjectName("title")
        subtitle = QLabel("Перевод того, что сейчас на экране")
        subtitle.setObjectName("subtitle")

        self.dot = QFrame()
        self.dot.setObjectName("dot")
        self.dot.setProperty("running", "false")
        self.status = QLabel("не запущено")
        self.status.setObjectName("status")
        self.status.setWordWrap(True)

        status_row = QHBoxLayout()
        status_row.setSpacing(10)
        status_row.addWidget(self.dot)
        status_row.addWidget(self.status, 1)

        bar = QFrame()
        bar.setObjectName("bar")
        card_inner = QVBoxLayout()
        card_inner.setContentsMargins(18, 16, 18, 16)
        card_inner.setSpacing(12)
        card_inner.addLayout(status_row)
        card_inner.addWidget(bar)
        card = QFrame()
        card.setObjectName("card")
        card.setLayout(card_inner)

        self.toggle = QPushButton("Запустить")
        self.settings = QPushButton("Ключ DeepL")
        self.settings.setObjectName("secondary")
        self.log_button = QPushButton("Лог")
        self.log_button.setObjectName("secondary")
        self.quit = QPushButton("Выход")
        self.quit.setObjectName("quit")

        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        buttons.addWidget(self.toggle, 2)
        buttons.addWidget(self.settings, 2)
        buttons.addWidget(self.log_button, 1)
        buttons.addWidget(self.quit, 1)

        hint = QLabel("F8 — запуск и остановка")
        hint.setObjectName("hint")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 26, 28, 22)
        layout.setSpacing(16)
        layout.addWidget(title)
        layout.addWidget(subtitle)
        layout.addWidget(card)
        layout.addLayout(buttons)
        layout.addWidget(hint)

        self.bridge = Bridge()
        self.bridge.items.connect(self.on_items)
        self.bridge.status.connect(self.on_status)

        self.queue: queue.Queue = queue.Queue()
        self.overlay = Overlay()
        self.pipeline = Pipeline(cfg, self.queue)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.drain)
        self.timer.start(80)

        self.toggle.clicked.connect(self.start_stop)
        self.settings.clicked.connect(self.edit_key)
        self.log_button.clicked.connect(self.open_log)
        self.quit.clicked.connect(self.shutdown)
        QTimer.singleShot(0, self.start_shortcut)

    def start_shortcut(self) -> None:
        from PySide6.QtGui import QKeySequence, QShortcut

        QShortcut(QKeySequence(HOTKEY), self, activated=self.start_stop)

    def _set_running(self, running: bool) -> None:
        self.dot.setProperty("running", "true" if running else "false")
        self.dot.style().unpolish(self.dot)
        self.dot.style().polish(self.dot)
        self.toggle.setText("Остановить" if running else "Запустить")

    def drain(self) -> None:
        """Разбирает очередь рабочего потока. На таймере, раз в 80 мс."""
        while True:
            try:
                kind, payload = self.queue.get_nowait()
            except queue.Empty:
                return
            if kind == "items":
                items, text = payload
                self.bridge.items.emit(items, text)
            else:
                self.bridge.status.emit(str(payload))

    def on_items(self, items: list[Item], text: str) -> None:
        # После «Стоп» поток мог успеть досчитать последний кадр и прислать
        # элементы в очередь: не воскрешаем оверлей на остановленном конвейере.
        self.overlay.set_items(items if self.pipeline.running else [])
        self.status.setText(text)

    def on_status(self, text: str) -> None:
        self.status.setText(text)
        if text.startswith(("сбой", "распознавание не", "захват экрана недоступен")):
            log_error(text)
            self._set_running(False)
            self.overlay.set_items([])

    def ask_key(self) -> bool:
        dlg = KeyDialog(self, self.cfg)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return False
        text = dlg.value()
        if not text:
            return False
        self.cfg.deepl_key = text
        self.cfg.save()
        return True

    def edit_key(self) -> None:
        if self.ask_key():
            self.status.setText("ключ сохранён")

    def open_log(self) -> None:
        log_info("открыт просмотр лога")
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(LOG)))

    def start_stop(self) -> None:
        if self.pipeline.running:
            self.pipeline.stop()
            self._set_running(False)
            self.overlay.set_items([])
            self.status.setText("остановлено")
            return
        if not self.cfg.deepl_key and not self.ask_key():
            return
        self._set_running(True)
        self.overlay.show_full()
        self.pipeline.start()

    def shutdown(self) -> None:
        self.pipeline.stop()
        QApplication.quit()

    def closeEvent(self, event) -> None:  # noqa: N802
        self.shutdown()
        event.accept()


def main() -> int:
    log_info("запуск")
    splash_text("Загрузка настроек…")
    cfg = Config().load()
    log_info("настройки загружены")

    splash_text("Загрузка интерфейса…")
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet(MATERIAL_DARK)
    app.setWindowIcon(app_icon())
    log_info("Qt готов")

    def fatal(exc_type, exc, tb) -> None:
        text = "".join(traceback.format_exception(exc_type, exc, tb))
        log_error(text)
        splash_close()
        try:
            QMessageBox.critical(
                None, "Подстрочник", "Ошибка запуска.\nПодробности: " + str(LOG)
            )
        except Exception:  # noqa: BLE001 — диалог может не успеть создаться
            pass

    sys.excepthook = fatal

    splash_text("Создание панели…")
    panel = Panel(cfg)
    log_info("панель создана")
    panel.status.setText("загрузка интерфейса…")
    app.processEvents()

    splash_text("Показ окна…")
    panel.show()
    app.processEvents()
    log_info("окно показано")

    if not cfg.deepl_key:
        panel.status.setText("нужен ключ DeepL — нажмите «Ключ DeepL»")
        log_info("ключ DeepL не задан")
    else:
        panel.status.setText("готово")
    log_info("готово")
    splash_close()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
