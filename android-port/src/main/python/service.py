"""Служба перевода: захват экрана, распознавание, конвейер, показ.

Всё тяжёлое — на рабочем потоке; служба лишь держит процесс живым.
Порядок запуска важен: сначала startForeground (иначе Android 14+
убивает процесс за захват без уведомления), потом getMediaProjection.

Разбор кадра (ImageReader → Bitmap) написан вручную, потому что у
Chaquopy нет обёрток над JNI-классами оригинала.
"""

# noinspection PyUnresolvedReferences
# Модули java/android/com.google существуют только внутри APK (Chaquopy),
# поэтому IDE не может их разрезолвить — это не ошибка.
import threading
import time
import traceback

from java import jint, jvoid, jarray, jbyte, static_proxy, Override
from java.nio import ByteBuffer
from android import R
from android.app import Notification, NotificationChannel, NotificationManager, Service
from android.content import Context, Intent
from android.content.pm import ServiceInfo
from android.graphics import Bitmap, PixelFormat, Point
from android.hardware.display import DisplayManager
from android.media import ImageReader
from android.media.projection import MediaProjection
from android.os import Build, Handler, IBinder, Looper, SystemClock
from android.util import Log
from android.view import Display, Surface
from com.google.android.gms.tasks import Tasks
from com.google.mlkit.vision.common import InputImage
from com.google.mlkit.vision.text import TextRecognition
from com.google.mlkit.vision.text.latin import TextRecognizerOptions

from core import (
    Pipeline,
    SCAN_MS,
    SAMPLE_BAND_PX,
    cjk_language,
    median_color,
    ring_points,
)
from keys import DEEPL_KEY
from overlay import Overlay

TAG = "Translator"
NOTIFICATION_ID = 1
CHANNEL_ID = "translator"
VIRTUAL_DISPLAY = "translator"
DPI = 100
PREFS = "last"
USER_PREFS = "podstrochnik"
OVERLAY_PREF = "overlay"
DEEPL_KEY_PREF = "deepl_key"

STATE = {"running": False, "debug": "перевод ещё не запускался"}

SERVICE_CLASS = "com.dmitrylegend.apitranslator.TranslateService"
EXTRA_RESULT_CODE = "resultCode"
EXTRA_RESULT_DATA = "resultData"

def _to_signed(color: int) -> int:
    """ARGB из Python int в знаковое 32-битное число.

    median_color отдаёт положительное число вроде 0xFF2E4A3C (4.2 млрд),
    а Java int живёт до 2.1 млрд. Chaquopy тогда передаёт цвет как long,
    Paint выбирает setColor(long), читает из старших битов ColorSpace ID
    и падает с IllegalArgumentException. Приведённое к знаку число влезает
    в int, и Java вызывает нормальное setColor(int).
    """
    return color - 0x100000000 if color > 0x7FFFFFFF else color

def _first_language(block):
    """Язык первого элемента строки; назвать его распознаватель не обязан."""
    try:
        return (
            block.getLines().get(0).getElements().get(0).getRecognizedLanguage()
        )
    except BaseException:
        return None

class StopCallback(static_proxy(MediaProjection.Callback)):
    """Пользователь нажал «остановить трансляцию» — гасим службу."""

    def __init__(self, service):
        super().__init__()
        self._service = service

    @Override(jvoid, [])
    def onStop(self):
        Log.i(TAG, "Пользователь прекратил захват экрана")
        self._service.stopSelf()

class TranslateService(
    static_proxy(Service, package="com.dmitrylegend.apitranslator")
):

    _projection = None
    _reader = None
    _virtual = None
    _overlay = None
    _recognizer = None
    _cjk_recognizers: dict = {}
    _pipeline = None
    _main = None
    _running = False
    _cap_w = 0
    _cap_h = 0
    _cap_deg = 0

    @Override(IBinder, [Intent])
    def onBind(self, intent):
        return None

    @Override(jint, [Intent, jint, jint])
    def onStartCommand(self, intent, flags, start_id):
        if intent is None:
            self.stopSelf()
            return Service.START_NOT_STICKY
        if self._running:
            return Service.START_NOT_STICKY
        try:
            self._start_capture(intent)
        except BaseException as e:
            Log.w(TAG, "Запуск не удался: %s" % e)
            self._save_error()
            self.stopSelf()
        return Service.START_NOT_STICKY

    @Override(jvoid, [])
    def onDestroy(self):
        Service.onDestroy(self)
        self._running = False
        STATE["running"] = False
        STATE["debug"] = "перевод остановлен"
        if self._virtual is not None:
            self._virtual.release()
            self._virtual = None
        if self._reader is not None:
            self._reader.close()
            self._reader = None
        if self._projection is not None:
            self._projection.stop()
            self._projection = None
        if self._recognizer is not None:
            self._recognizer.close()
            self._recognizer = None
        # Кеш словарём владеет класс: без очистки следующая служба получила бы
        # уже закрытые клиенты.
        for recognizer in self._cjk_recognizers.values():
            recognizer.close()
        self._cjk_recognizers = {}
        if self._overlay is not None:
            self._overlay.close()
            self._overlay = None

    def _start_capture(self, intent):
        self._prefs().edit().remove("error").apply()
        result_code = intent.getIntExtra(EXTRA_RESULT_CODE, 0)
        result_data = self._read_result_data(intent)
        if result_data is None:
            Log.e(TAG, "Экран не захвачен: от Activity не пришёл resultData")
            self.stopSelf()
            return
        self._main = Handler(Looper.getMainLooper())
        self._go_foreground(self._notification())
        manager = self.getSystemService(Context.MEDIA_PROJECTION_SERVICE)
        projection = manager.getMediaProjection(result_code, result_data)
        if projection is None:
            Log.e(TAG, "getMediaProjection вернул null")
            self.stopSelf()
            return
        self._projection = projection
        projection.registerCallback(StopCallback(self), self._main)
        self._recognizer = TextRecognition.getClient(
            TextRecognizerOptions.DEFAULT_OPTIONS
        )
        if self._overlay_enabled():
            self._overlay = Overlay(self)
            self._overlay.show()
        if not self._ensure_capture():
            Log.e(TAG, "Захват экрана не создаётся")
            self.stopSelf()
            return
        self._pipeline = Pipeline(self._deepl_key())
        self._running = True
        STATE["running"] = True
        STATE["debug"] = "перевод запущен"
        threading.Thread(target=self._loop, daemon=True).start()

    def _go_foreground(self, notification):
        if Build.VERSION.SDK_INT >= 29:
            self.startForeground(
                NOTIFICATION_ID,
                notification,
                ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION,
            )
        else:
            self.startForeground(NOTIFICATION_ID, notification)

    def _read_result_data(self, intent):
        if Build.VERSION.SDK_INT >= 33:
            return intent.getParcelableExtra(EXTRA_RESULT_DATA, Intent)
        return intent.getParcelableExtra(EXTRA_RESULT_DATA)

    def _loop(self):
        while self._running:
            try:
                self._frame()
            except BaseException as e:
                STATE["debug"] = "сбой в конвейере: %s: %s" % (type(e).__name__, e)
            time.sleep(SCAN_MS / 1000.0)

    def _frame(self):
        if not self._ensure_capture():
            STATE["debug"] = "захват экрана не создаётся"
            return
        image = None
        try:
            image = self._reader.acquireLatestImage()
        except BaseException as e:
            STATE["debug"] = "ошибка кадра: %s: %s" % (type(e).__name__, e)
            return
        if image is None:
            STATE["debug"] = "кадров нет: картинка ещё не пришла"
            return
        try:
            self._process(image)
        finally:
            image.close()

    def _process(self, image):
        deg = ((self._rotation_degrees() - self._cap_deg) % 360 + 360) % 360
        bitmap = None
        try:
            bitmap = self._to_bitmap(image)
        except BaseException as e:
            STATE["debug"] = "кадр в Bitmap не получился: %s: %s" % (
                type(e).__name__,
                e,
            )
            return
        try:
            self._process_frame(bitmap, deg)
        finally:
            bitmap.recycle()

    def _to_bitmap(self, image):
        """RGBA-кадр в Bitmap: чтение с учётом rowStride, запись одним куском."""
        plane = image.getPlanes()[0]
        buffer = plane.getBuffer()
        row_stride = plane.getRowStride()
        pixel_stride = plane.getPixelStride()
        w = image.getWidth()
        h = image.getHeight()
        needed = (h - 1) * row_stride + w * pixel_stride
        raw = jarray(jbyte)(needed)
        buffer.get(raw)
        data = bytes(raw)
        # Строки кадра идут с хвостом-набивкой до rowStride: выбрасываем его.
        packed = b"".join(
            data[y * row_stride : y * row_stride + w * pixel_stride]
            for y in range(h)
        )
        frame = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
        buf = ByteBuffer.allocateDirect(w * h * 4)
        buf.put(packed)
        buf.rewind()
        frame.copyPixelsFromBuffer(buf)
        return frame

    def _process_frame(self, bitmap, deg):
        now = SystemClock.elapsedRealtime()
        try:
            result = Tasks.await_(
                self._recognizer.process(InputImage.fromBitmap(bitmap, deg))
            )
        except BaseException as e:
            STATE["debug"] = "распознавание не удалось: %s: %s" % (
                type(e).__name__,
                e,
            )
            return
        readings = self._readings_from(result)
        # latin-детектор ML Kit CJK не видит: если нашли CJK — пробуем с клиентом,
        # который умеет эти языки, и берём результат оттуда.
        cjk_lang = None
        for _box, src, _lang in readings:
            cjk_lang = cjk_language(src) or cjk_lang
        if cjk_lang:
            try:
                result = Tasks.await_(
                    self._cjk_recognizer(cjk_lang).process(
                        InputImage.fromBitmap(bitmap, deg)
                    )
                )
                readings = self._readings_from(result)
            except BaseException as e:
                STATE["debug"] = "распознавание не удалось: %s: %s" % (
                    type(e).__name__,
                    e,
                )
                return
        items, changed, status = self._pipeline.frame(
            readings, lambda b: self._sample_color(bitmap, b), now
        )
        STATE["debug"] = status
        # Оверлей создаётся один раз при старте: тумблер, включённый позже,
        # подхватится только со следующего запуска.
        if changed and self._overlay is not None and self._overlay_enabled():
            self._overlay.draw(items)

    def _readings_from(self, result):
        """Java-список не итерируется из Python: ходим явным итератором."""
        readings = []
        blocks = result.getTextBlocks().iterator()
        while blocks.hasNext():
            block = blocks.next()
            box = block.getBoundingBox()
            if box is None:
                continue
            src = block.getText().strip()
            readings.append(
                ((box.left, box.top, box.right, box.bottom), src, _first_language(block))
            )
        return readings

    def _sample_color(self, bitmap, box):
        """Цвет фона вокруг рамки: один getPixels на блок вместо точки за точкой.

        getPixel — нативный вызов на каждую точку; для полосы в пару тысяч
        точек это тысячи переходов в JNI на кадр. Читается прямоугольник
        вокруг рамки одним вызовом, дальше берём из массива по индексам.
        Точки за кадром отбрасываются здесь же: в массив их просто нет.
        """
        left, top, right, bottom = box
        w = bitmap.getWidth()
        h = bitmap.getHeight()
        l = max(0, left - SAMPLE_BAND_PX)
        t = max(0, top - SAMPLE_BAND_PX)
        r = min(w, right + SAMPLE_BAND_PX + 1)
        b = min(h, bottom + SAMPLE_BAND_PX + 1)
        bw = r - l
        bh = b - t
        if bw <= 0 or bh <= 0:
            return _to_signed(median_color([]))
        buf = jarray(jint)(bw * bh)
        bitmap.getPixels(buf, 0, bw, l, t, bw, bh)
        samples = [
            buf[(y - t) * bw + (x - l)]
            for x, y in ring_points(left, top, right, bottom, SAMPLE_BAND_PX)
            if l <= x < r and t <= y < b
        ]
        return _to_signed(median_color(samples))

    def _ensure_capture(self):
        projection = self._projection
        if projection is None:
            return False
        size = self._screen_size()
        if size is None:
            return False
        deg = self._rotation_degrees()
        if (
            self._reader is not None
            and size == (self._cap_w, self._cap_h)
            and deg == self._cap_deg
        ):
            return True
        first = self._reader is None
        w, h = size
        new_reader = ImageReader.newInstance(w, h, PixelFormat.RGBA_8888, 2)
        flags = (
            DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR
            | DisplayManager.VIRTUAL_DISPLAY_FLAG_PRESENTATION
        )
        try:
            new_virtual = projection.createVirtualDisplay(
                VIRTUAL_DISPLAY, w, h, DPI, flags, new_reader.getSurface(), None, None
            )
        except BaseException as e:
            Log.w(TAG, "Виртуальный дисплей не создался: %s" % e)
            new_reader.close()
            return False
        if self._virtual is not None:
            self._virtual.release()
        if self._reader is not None:
            self._reader.close()
        self._reader = new_reader
        self._virtual = new_virtual
        self._cap_w, self._cap_h, self._cap_deg = w, h, deg
        if self._overlay is not None:
            self._overlay.resize(w, h)
        if not first:
            self._pipeline.reset()
        return True

    def _screen_size(self):
        wm = self.getSystemService(Context.WINDOW_SERVICE)
        if Build.VERSION.SDK_INT >= 30:
            bounds = wm.getMaximumWindowMetrics().getBounds()
            return (bounds.width(), bounds.height())
        point = Point()
        wm.getDefaultDisplay().getRealSize(point)
        return (point.x, point.y)

    def _rotation_degrees(self):
        manager = self.getSystemService(Context.DISPLAY_SERVICE)
        display = manager.getDisplay(Display.DEFAULT_DISPLAY)
        if display is None:
            return 0
        rotation = display.getRotation()
        return {
            Surface.ROTATION_0: 0,
            Surface.ROTATION_90: 90,
            Surface.ROTATION_180: 180,
            Surface.ROTATION_270: 270,
        }[rotation]

    def _notification(self):
        manager = self.getSystemService(Context.NOTIFICATION_SERVICE)
        manager.createNotificationChannel(
            NotificationChannel(
                CHANNEL_ID, "Перевод экрана", NotificationManager.IMPORTANCE_LOW
            )
        )
        return (
            Notification.Builder(self, CHANNEL_ID)
            .setContentTitle("Перевод экрана")
            .setContentText("Идёт распознавание и перевод")
            .setSmallIcon(R.drawable.ic_menu_search)
            .build()
        )

    def _save_error(self):
        text = traceback.format_exc()[:1200]
        self._prefs().edit().putString("error", text).apply()

    def _prefs(self):
        return self.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    def _user_prefs(self):
        return self.getSharedPreferences(USER_PREFS, Context.MODE_PRIVATE)

    def _overlay_enabled(self) -> bool:
        """Тумблер оверлея из настроек Compose UI (файл «podstrochnik»)."""
        try:
            return self._user_prefs().getBoolean(OVERLAY_PREF, True)
        except BaseException:
            return True

    def _cjk_recognizer(self, lang: str):
        """ML Kit клиент для CJK: latin-детектор туда не заходит.

        Клиент кешируется по языку: один и тот же (например, японский) не
        пересоздаём на каждый кадр.
        """
        rec = self._cjk_recognizers.get(lang)
        if rec is None:
            rec = TextRecognition.getClient(
                TextRecognizerOptions.Builder().setLanguage(lang).build()
            )
            self._cjk_recognizers[lang] = rec
        return rec

    def _deepl_key(self) -> str:
        """Ключ из настроек UI или из сборки (CI)."""
        key = ""
        try:
            key = self._user_prefs().getString(DEEPL_KEY_PREF, "") or ""
        except BaseException:
            key = ""
        return key or DEEPL_KEY
