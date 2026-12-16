"""Чистая логика Подстрокника: строки, рамки, стабилизация.

Мусор от сжатия видео держится на экране ровно столько, сколько длится
кадр, и проходит проверку дважды, но не трижды. Меньше — начинаются
выдуманные строки, больше — ощутимая задержка.

Правила живут в одном месте: Android читает их из
android-port/src/main/python/core.py, десктоп — из этого модуля. Одна
логика, разные оболочки (графика / OCR / Qt), одна проверка — тесты.
"""

SCAN_MS = 700           # пауза между кадрами
STABLE_SCANS = 3        # столько кадров подряд нужно, чтобы отправить в DeepL
LINE_TTL_MS = 4_000     # не видели столько — строка ушла с экрана
MAX_LINES = 60          # страховка от утечки
SAME_PLACE = 0.5        # порог перекрытия рамок, см. same_place()
ALLOWED_PUNCT = " .,!?;:'\"()-%+—…"
MIN_BOX_PX = 26
TARGET_LANG = "RU"
RETRY_MS = 4_000        # пауза перед повтором перевода после сбоя сети


def retry_delay_ms(tries: int) -> int:
    """Пауза перед повтором растёт с числом попыток, но не больше чем в 4 раза."""
    return RETRY_MS * min(max(tries, 1), 4)


def normalize(s: str) -> str:
    """Ключ для сравнения строк: без пробелов, знаков и регистра."""
    return "".join(c for c in s.lower() if c.isalnum())


def edit_distance_within(a: str, b: str, limit: int) -> bool:
    """Отличаются ли строки не более чем на limit правок (вставка/удаление/замена)."""
    if a == b:
        return True
    if abs(len(a) - len(b)) > limit:
        return False
    previous = list(range(len(b) + 1))
    for i in range(1, len(a) + 1):
        current = [i]
        best = i
        for j in range(1, len(b) + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            current.append(
                min(current[j - 1] + 1, previous[j] + 1, previous[j - 1] + cost)
            )
            best = min(best, current[j])
        if best > limit:
            return False
        previous = current
    return previous[len(b)] <= limit


def box_overlap(a, b) -> float:
    """Насколько две рамки (left, top, right, bottom) описывают одно место."""
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    shared = w * h
    area_a = (a[2] - a[0]) * (a[3] - a[1])
    area_b = (b[2] - b[0]) * (b[3] - b[1])
    union = area_a + area_b - shared
    return shared / union if union > 0 else 0.0


def same_place(a, b) -> bool:
    """Тот же кусок экрана ли это: рамка могла уехать — это уже другое место."""
    return box_overlap(a, b) >= SAME_PLACE


def looks_like_text(s: str) -> bool:
    """Похоже ли это вообще на текст.

    Требования намеренно грубые: букв несколько, и идут подряд, без
    разнородного мусора. «8Зр|Зо», распознанное из лица, этому не отвечает.

    ponytail: грубая эвристика. Настоящий фильтр один — стабильность на
    STABLE_SCANS кадрах.
    """
    if sum(c.isalpha() for c in s) < 3:
        return False
    allowed = sum(c.isalnum() or c in ALLOWED_PUNCT for c in s)
    return allowed >= len(s) * 3 // 4


def is_russian(s: str) -> bool:
    """Похоже ли, что строка уже на русском.

    Считаем кириллицу: если букв больше половины и почти все они кириллические,
    переводить нечего.
    """
    letters = [c for c in s if c.isalpha()]
    if len(letters) < 3:
        return False
    cyr = sum("\u0400" <= c <= "\u04ff" for c in letters)
    return cyr / len(letters) > 0.7
