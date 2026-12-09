"""Тесты отрисовки оверлея без телефона и Android SDK.

Модули java/android exist только внутри APK (Chaquopy), поэтому перед
импортом overlay.py подменяем их заглушками. Проверяется именно решение
рисовать: цвет заливки, цвет текста, размер и центрирование — то, что и
 делает дизайн оверлея таким же, как на ПК.
"""

import sys
import types
import unittest
from os.path import dirname, join

sys.path.insert(0, join(dirname(__file__), "src", "main", "python"))


def _module(name):
    m = types.ModuleType(name)
    m.__path__ = []
    sys.modules[name] = m
    return m


# --- Заглушки java/android ----------------------------------------------------

java = _module("java")
java.dynamic_proxy = lambda base: type("Proxy", (), {})
java_lang = _module("java.lang")


class _Runnable:
    pass


java_lang.Runnable = _Runnable

_android = _module("android")
_content = _module("android.content")
_content.Context = type("Context", (), {})
_graphics = _module("android.graphics")


class _Paint:
    ANTI_ALIAS_FLAG = 1

    class Style:
        FILL = 0

    def __init__(self, *args):
        self.color = None

    def setStyle(self, style):
        pass

    def setColor(self, color):
        self.color = color


class _Canvas:
    def __init__(self):
        self.rects = []
        self.saves = 0
        self.moves = []
        self.restores = 0

    def drawRect(self, left, top, right, bottom, paint):
        self.rects.append((left, top, right, bottom, paint.color))

    def save(self):
        self.saves += 1

    def translate(self, x, y):
        self.moves.append((x, y))

    def restore(self):
        self.restores += 1


class _Bitmap:
    class Config:
        ARGB_8888 = 1

    @staticmethod
    def createBitmap(width, height, config):
        return _Bitmap()

    def eraseColor(self, color):
        pass


class _TextPaint(_Paint):
    def __init__(self, *args):
        super().__init__(*args)
        self.text_size = 0
        self.bold = False

    def setTextSize(self, size):
        self.text_size = size

    def setFakeBoldText(self, bold):
        self.bold = bold


class _Layout:
    class Alignment:
        ALIGN_CENTER = 1


class _FakeLayout:
    def __init__(self, text, width, size):
        self.text = text
        self.width = width
        self.size = size

    def getHeight(self):
        return 20

    def draw(self, canvas):
        pass


class _Builder:
    def __init__(self, text, width, paint):
        self._text = text
        self._width = width
        self._paint = paint

    @staticmethod
    def obtain(text, start, end, paint, width):
        return _Builder(text, width, paint)

    def setAlignment(self, alignment):
        return self

    def setIncludePad(self, include):
        return self

    def setLineSpacing(self, add, mult):
        return self

    def build(self):
        return _FakeLayout(self._text, self._width, self._paint.text_size)


class _Color:
    WHITE = 0xFFFFFFFF


class _PixelFormat:
    TRANSLUCENT = -3


class _Handler:
    def __init__(self, looper):
        self.posted = []

    def post(self, runnable):
        self.posted.append(runnable)


class _Looper:
    @staticmethod
    def getMainLooper():
        return "main"


_os = _module("android.os")
_os.Handler = _Handler
_os.Looper = _Looper
_text = _module("android.text")
_text.Layout = _Layout
_text.StaticLayout = type("StaticLayout", (), {"Builder": _Builder})
_text.TextPaint = _TextPaint
_util = _module("android.util")
_util.Log = type("Log", (), {"w": staticmethod(lambda *args: None)})
_view = _module("android.view")
_view.WindowManager = type("WindowManager", (), {"LayoutParams": object})
_widget = _module("android.widget")
_widget.ImageView = type("ImageView", (), {})

_graphics.Bitmap = _Bitmap
_graphics.Canvas = _Canvas
_graphics.Color = _Color
_graphics.Paint = _Paint
_graphics.PixelFormat = _PixelFormat

from core import Item  # noqa: E402 — после подмены java/android
from overlay import Overlay  # noqa: E402


class OverlayDrawTest(unittest.TestCase):
    def _draw(self, items):
        overlay = Overlay(object())
        overlay._view = object()
        overlay._bitmap = _Bitmap()
        overlay._shown = _Bitmap()
        overlay._canvas = _Canvas()
        overlay._shown_canvas = _Canvas()
        overlay.draw(items)
        return overlay

    def test_pc_design_fill_and_text(self):
        items = [
            Item((0, 0, 100, 40), "привет", 0xFF00FF00, 5.0),
            Item((10, 50, 110, 90), "мир", 0xFFFFFFFF, 30.0),
        ]
        overlay = self._draw(items)
        # Фон и текст не зависят от цвета original: дизайн ПК фиксирован.
        self.assertEqual(overlay._canvas.rects, [
            (0, 0, 100, 40, 0xAA000000),
            (10, 50, 110, 90, 0xAA000000),
        ])
        self.assertEqual(overlay._fill_paint.color, 0xAA000000)
        self.assertEqual(overlay._text_paint.color, _Color.WHITE)

    def test_pc_text_size_with_floor(self):
        overlay = self._draw([Item((0, 0, 100, 40), "привет", 0, 5.0)])
        self.assertEqual(overlay._text_paint.text_size, 12)
        overlay = self._draw([Item((0, 0, 100, 40), "привет", 0, 30.7)])
        self.assertEqual(overlay._text_paint.text_size, 30)

    def test_text_is_vertically_centered(self):
        # Высота рамки 40, layout 20 → отступ сверху 10.
        overlay = self._draw([Item((0, 0, 100, 40), "привет", 0, 20.0)])
        self.assertEqual(overlay._canvas.moves, [(0, 10)])
        self.assertEqual(overlay._canvas.saves, 1)
        self.assertEqual(overlay._canvas.restores, 1)

    def test_result_is_posted_to_main_thread(self):
        overlay = self._draw([Item((0, 0, 100, 40), "привет", 0, 20.0)])
        self.assertEqual(len(overlay._handler.posted), 1)

    def test_draw_alternates_buffers(self):
        # Соседние кадры не должны рисоваться в один буфер: тот, что на экране,
        # главный поток ещё может читать.
        overlay = self._draw([])
        first = overlay._canvas
        overlay.draw([])
        self.assertIsNot(first, overlay._canvas)
        overlay.draw([])
        self.assertIs(first, overlay._canvas)

    def test_zero_width_box_is_skipped(self):
        overlay = self._draw([Item((5, 0, 5, 40), "привет", 0, 20.0)])
        self.assertEqual(overlay._canvas.rects, [])
        self.assertEqual(len(overlay._handler.posted), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
