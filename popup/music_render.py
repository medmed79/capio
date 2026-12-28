"""Compact engraved music examples for fenced ``music`` blocks.

A translated music example arrives as a fenced ``music`` block whose body is
either raw notation (condensed MusiXTeX/LilyPond) or the canonical one-line
``CAPIO-MUSIC:...`` token produced by :mod:`translators.music_notation`.  Chat
and popup replace a parsed canonical block with a small, single-staff engraved
example instead of showing a code listing or a row of ``♪`` markers.

The block keeps its ``BlockCodeFence`` property: speech blanks it and highlight
never paints over it, exactly like every other code block.
"""
from __future__ import annotations

from collections import OrderedDict
import math
import os

from PySide6.QtCore import QPointF, QRectF, Qt, QUrl
from PySide6.QtGui import (
    QBrush, QColor, QFont, QFontDatabase, QImage, QPainter, QPainterPath,
    QPen, QTextCursor, QTextDocument, QTextFormat, QTextImageFormat, QTransform,
)

from translators.music_notation import (
    MUSIC_TOKEN_PREFIX, MusicExample, MusicNote, example_to_token,
    parse_music_body,
)


_LETTER_INDEX = {letter: index for index, letter in enumerate("CDEFGAB")}
_STAFF_BOTTOM = {
    "treble": 4 * 7 + _LETTER_INDEX["E"],   # E4
    "bass": 2 * 7 + _LETTER_INDEX["G"],     # G2
    "alto": 3 * 7 + _LETTER_INDEX["F"],     # F3
    "tenor": 3 * 7 + _LETTER_INDEX["D"],    # D3
}
_CLEF_GLYPHS = {
    "treble": "\U0001D11E",
    "bass": "\U0001D122",
    "alto": "\U0001D121",
    "tenor": "\U0001D121",
}
_REST_GLYPHS = {
    1: "\U0001D13B",
    2: "\U0001D13C",
    4: "\U0001D13D",
    8: "\U0001D13E",
    16: "\U0001D13F",
    32: "\U0001D140",
}
_ACCIDENTAL_GLYPHS = {1: "\u266F", -1: "\u266D"}

_SYMBOL_FAMILY: str | None = None
_TEXT_FAMILY: str | None = None
_GLYPH_PATH_CACHE: dict[tuple[str, str, bool], QPainterPath] = {}
_IMAGE_CACHE: OrderedDict[tuple, tuple[QImage, float, float]] = OrderedDict()
_SUPERSAMPLE = 3


def _symbol_family() -> str:
    global _SYMBOL_FAMILY
    if _SYMBOL_FAMILY is not None:
        return _SYMBOL_FAMILY
    families = set(QFontDatabase.families())
    for name in (
        "Bravura", "Noto Music", "Segoe UI Symbol", "Cambria Math",
        "Arial Unicode MS", "DejaVu Sans",
    ):
        if name in families:
            _SYMBOL_FAMILY = name
            return name
    windir = (
        os.environ.get("WINDIR") or os.environ.get("SystemRoot") or r"C:\Windows"
    )
    for filename in (
        "seguisym.ttf", "cambria.ttc", "segoeui.ttf", "arial.ttf",
        "DejaVuSans.ttf",
    ):
        path = os.path.join(windir, "Fonts", filename)
        if not os.path.exists(path):
            continue
        font_id = QFontDatabase.addApplicationFont(path)
        if font_id < 0:
            continue
        loaded = QFontDatabase.applicationFontFamilies(font_id)
        if loaded:
            _SYMBOL_FAMILY = loaded[0]
            return _SYMBOL_FAMILY
    _SYMBOL_FAMILY = "Segoe UI Symbol"
    return _SYMBOL_FAMILY


def _text_family() -> str:
    global _TEXT_FAMILY
    if _TEXT_FAMILY is not None:
        return _TEXT_FAMILY
    families = set(QFontDatabase.families())
    for name in ("Times New Roman", "Georgia", "Cambria", "DejaVu Serif"):
        if name in families:
            _TEXT_FAMILY = name
            return name
    _TEXT_FAMILY = "Times New Roman"
    return _TEXT_FAMILY


def _glyph_path(char: str, family: str, bold: bool = False) -> QPainterPath:
    key = (char, family, bold)
    cached = _GLYPH_PATH_CACHE.get(key)
    if cached is not None:
        return cached
    font = QFont(family)
    font.setPixelSize(100)
    font.setBold(bold)
    path = QPainterPath()
    path.addText(0, 0, font, char)
    _GLYPH_PATH_CACHE[key] = path
    return path


def _fit_path(path: QPainterPath, target: QRectF) -> QPainterPath:
    if path.isEmpty():
        return path
    source = path.boundingRect()
    if source.width() <= 0 or source.height() <= 0:
        return path
    scale = min(
        target.width() / source.width(),
        target.height() / source.height(),
    )
    tx = target.center().x() - (
        source.x() + source.width() / 2.0) * scale
    ty = target.center().y() - (
        source.y() + source.height() / 2.0) * scale
    transform = QTransform()
    transform.translate(tx, ty)
    transform.scale(scale, scale)
    return transform.map(path)


def _draw_glyph(
    painter: QPainter, char: str, family: str, target: QRectF,
    color: QColor, *, bold: bool = False,
) -> bool:
    path = _fit_path(_glyph_path(char, family, bold), target)
    if path.isEmpty():
        return False
    painter.fillPath(path, color)
    return True


def _diatonic(pitch) -> int:
    return pitch.octave * 7 + _LETTER_INDEX.get(pitch.letter, 0)


def _prepare_measures(
    example: MusicExample, clef: str,
) -> list[list[MusicNote]]:
    """Centre an example whose absolute octave is wildly outside the staff."""
    bottom = _STAFF_BOTTOM[clef]
    steps = [
        _diatonic(pitch) - bottom
        for note in example.notes
        for pitch in note.pitches
    ]
    shift = 0
    if steps:
        ordered = sorted(steps)
        median = ordered[len(ordered) // 2]
        while median > 11:
            median -= 7
            shift -= 1
        while median < -3:
            median += 7
            shift += 1

    def shifted(note: MusicNote) -> MusicNote:
        if shift == 0:
            return note
        return MusicNote(
            [
                type(pitch)(
                    pitch.letter, pitch.accidental, pitch.octave + shift)
                for pitch in note.pitches
            ],
            note.duration, note.dotted,
        )

    return [[shifted(note) for note in measure] for measure in example.measures]


def _layout(example: MusicExample) -> dict:
    clef = example.clef if example.clef in _STAFF_BOTTOM else "treble"
    bottom = _STAFF_BOTTOM[clef]
    measures = _prepare_measures(example, clef)

    pad_left = 0.65
    pad_right = 0.65
    clef_width = 2.6 if clef in ("treble", "bass") else 2.0
    time_width = 1.9 if example.meter else 0.0
    x = pad_left + clef_width - 0.1
    time_center = None
    if example.meter:
        time_center = x + time_width / 2.0
        x += time_width + 0.25
    x += 0.35

    min_y = -2.9
    max_y = 6.1
    layout_measures: list[dict] = []
    for measure in measures:
        placed: list[dict] = []
        for note in measure:
            if note.is_rest:
                steps: list[int] = []
                offsets: list[float] = [0.0]
            else:
                step_pairs = sorted(
                    (_diatonic(pitch) - bottom, pitch)
                    for pitch in note.pitches
                )
                steps = [step for step, _pitch in step_pairs]
                offsets = []
                offset = 0.0
                previous_step = None
                for step in steps:
                    if previous_step is not None and step - previous_step < 2:
                        offset += 0.72
                    offsets.append(offset)
                    previous_step = step
            acc_count = 0
            if not note.is_rest:
                acc_count = max(
                    (abs(pitch.accidental) for pitch in note.pitches),
                    default=0,
                )
            reserve = acc_count * 0.72 + (0.12 if acc_count else 0.0)
            note_x = x + reserve + 0.58
            max_offset = max(offsets) if offsets else 0.0
            placed.append({
                "note": note,
                "x": note_x,
                "steps": steps,
                "offsets": offsets,
            })
            if not note.is_rest:
                ys = [4.0 - step * 0.5 for step in steps]
                for y in ys:
                    min_y = min(min_y, y - 0.65)
                    max_y = max(max_y, y + 0.65)
                if note.duration != 1:
                    up = (sum(steps) / len(steps)) < 4.0
                    flags = 2 if note.duration >= 16 else (
                        1 if note.duration == 8 else 0)
                    if up:
                        min_y = min(min_y, min(ys) - 3.15 - 0.55 * flags)
                    else:
                        max_y = max(max_y, max(ys) + 3.15 + 0.55 * flags)
            else:
                min_y = min(min_y, 0.4)
                max_y = max(max_y, 4.9)
            x += reserve + 0.58 + max_offset + 1.75 + (
                0.22 if note.dotted else 0.0)
        if measure:
            x += 0.15
            bar_x = x
            x += 0.55
        else:
            bar_x = None
        layout_measures.append({"notes": placed, "bar_x": bar_x})
    return {
        "clef": clef,
        "bottom": bottom,
        "width": x + pad_right,
        "min_y": min_y,
        "max_y": max_y,
        "pad_left": pad_left,
        "clef_width": clef_width,
        "time_center": time_center,
        "measures": layout_measures,
    }


def _draw_staff(painter: QPainter, layout: dict, color: QColor) -> None:
    width = layout["width"]
    pen = QPen(color, 0.075)
    pen.setCapStyle(Qt.PenCapStyle.FlatCap)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    for line in range(5):
        y = float(line)
        painter.drawLine(QPointF(0.35, y), QPointF(width - 0.35, y))


def _draw_clef_and_meter(
    painter: QPainter, example: MusicExample, layout: dict, color: QColor,
) -> None:
    clef = layout["clef"]
    cx = layout["pad_left"] + layout["clef_width"] / 2.0 - 0.08
    symbol_family = _symbol_family()
    glyph = _CLEF_GLYPHS[clef]
    if clef == "treble":
        box = QRectF(cx - 1.1, -1.45, 2.2, 6.75)
    elif clef == "bass":
        box = QRectF(cx - 1.2, -0.45, 2.4, 4.95)
    else:
        box = QRectF(cx - 0.95, 0.15, 1.9, 3.7)
    if not _draw_glyph(painter, glyph, symbol_family, box, color):
        fallback = {"treble": "G", "bass": "F"}.get(clef, "C")
        _draw_glyph(
            painter, fallback, _text_family(), box, color, bold=True)

    if not example.meter or layout["time_center"] is None:
        return
    tx = layout["time_center"]
    text_family = _text_family()
    meter = example.meter
    if meter in {"C", "c"}:
        _draw_glyph(
            painter, "C", text_family,
            QRectF(tx - 0.65, 0.35, 1.3, 3.3), color, bold=True)
        return
    if "/" not in meter:
        return
    numerator, denominator = meter.split("/", 1)
    for digit_text, center_y in ((numerator, 1.0), (denominator, 3.0)):
        count = max(1, len(digit_text))
        cell = 1.05 / count
        start = tx - 1.05 / 2.0
        for digit_index, digit in enumerate(digit_text):
            cell_center = start + cell * (digit_index + 0.5)
            _draw_glyph(
                painter, digit, text_family,
                QRectF(
                    cell_center - cell * 0.48, center_y - 0.85,
                    cell * 0.96, 1.7,
                ),
                color, bold=True,
            )


def _draw_accidental(
    painter: QPainter, symbol: int, cx: float, cy: float, color: QColor,
) -> None:
    glyph = _ACCIDENTAL_GLYPHS.get(symbol)
    if glyph is None:
        return
    if symbol > 0:
        box = QRectF(cx - 0.46, cy - 1.12, 0.92, 2.24)
    else:
        box = QRectF(cx - 0.42, cy - 1.18, 0.84, 2.2)
    if not _draw_glyph(painter, glyph, _symbol_family(), box, color):
        pen = QPen(color, 0.11)
        painter.setPen(pen)
        if symbol > 0:
            painter.drawLine(
                QPointF(cx - 0.25, cy - 0.8), QPointF(cx - 0.05, cy + 0.8))
            painter.drawLine(
                QPointF(cx + 0.05, cy - 0.8), QPointF(cx + 0.25, cy + 0.8))
        else:
            painter.drawLine(
                QPointF(cx + 0.1, cy - 1.0), QPointF(cx + 0.1, cy + 0.9))


def _draw_rest(
    painter: QPainter, note: MusicNote, cx: float, color: QColor,
) -> None:
    glyph = _REST_GLYPHS.get(note.duration, _REST_GLYPHS[4])
    box = QRectF(cx - 0.62, 0.85, 1.24, 2.35)
    if not _draw_glyph(painter, glyph, _symbol_family(), box, color):
        pen = QPen(color, 0.14)
        painter.setPen(pen)
        painter.drawLine(QPointF(cx - 0.2, 1.1), QPointF(cx + 0.2, 2.1))
        painter.drawLine(QPointF(cx + 0.2, 2.1), QPointF(cx - 0.2, 2.9))


def _draw_ledger_line(
    painter: QPainter, cx: float, ly: float, color: QColor,
) -> None:
    pen = QPen(color, 0.08)
    pen.setCapStyle(Qt.PenCapStyle.FlatCap)
    painter.setPen(pen)
    painter.drawLine(QPointF(cx - 0.95, ly), QPointF(cx + 0.95, ly))


def _draw_note(painter: QPainter, placed: dict, color: QColor) -> None:
    note: MusicNote = placed["note"]
    note_x = placed["x"]
    if note.is_rest:
        _draw_rest(painter, note, note_x, color)
        return
    steps = placed["steps"]
    offsets = placed["offsets"]
    ys = [4.0 - step * 0.5 for step in steps]
    ordered_pitches = sorted(note.pitches, key=_diatonic)
    acc_count = max(
        (abs(pitch.accidental) for pitch in note.pitches), default=0)
    if acc_count:
        for pitch, y in zip(ordered_pitches, ys):
            count = abs(pitch.accidental)
            if not count:
                continue
            sign = 1 if pitch.accidental > 0 else -1
            for k in range(count):
                column = acc_count - 1 - k
                cx = note_x - 0.86 - column * 0.72
                _draw_accidental(painter, sign, cx, y, color)
    for step, dx, y in zip(steps, offsets, ys):
        cx = note_x + dx
        if step <= -2:
            ledger = -2
            while ledger >= step:
                _draw_ledger_line(
                    painter, cx, 4.0 - ledger * 0.5, color)
                ledger -= 2
        elif step >= 10:
            ledger = 10
            while ledger <= step:
                _draw_ledger_line(
                    painter, cx, 4.0 - ledger * 0.5, color)
                ledger += 2
        whole = note.duration == 1
        rx = 0.82 if whole else 0.62
        head = QPainterPath()
        head.addEllipse(QPointF(0.0, 0.0), rx, 0.43)
        transform = QTransform()
        transform.translate(cx, y)
        transform.rotate(-20.0)
        head = transform.map(head)
        if whole or note.duration == 2:
            painter.setPen(QPen(color, 0.17))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(head)
        else:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(color))
            painter.drawPath(head)
    if note.dotted:
        for step, dx, y in zip(steps, offsets, ys):
            dot_y = y - 0.5 if step % 2 == 0 else y
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(color))
            painter.drawEllipse(
                QPointF(note_x + dx + 0.95, dot_y), 0.16, 0.16)
    if note.duration == 1:
        return
    up = (sum(steps) / len(steps)) < 4.0
    if up:
        stem_x = note_x + max(offsets) + 0.55
        tip_y = min(ys) - 3.15
        start_y = max(ys) + 0.12
    else:
        stem_x = note_x - 0.55
        tip_y = max(ys) + 3.15
        start_y = min(ys) - 0.12
    pen = QPen(color, 0.115)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    painter.setPen(pen)
    painter.drawLine(QPointF(stem_x, start_y), QPointF(stem_x, tip_y))
    flags = 2 if note.duration >= 16 else (1 if note.duration == 8 else 0)
    for flag_index in range(flags):
        flag_pen = QPen(color, 0.15)
        flag_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(flag_pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        path = QPainterPath()
        if up:
            top = tip_y + flag_index * 0.72
            path.moveTo(stem_x, top)
            path.cubicTo(
                stem_x + 1.45, top + 0.45,
                stem_x + 1.35, top + 1.35,
                stem_x + 0.42, top + 1.82,
            )
        else:
            bottom = tip_y - flag_index * 0.72
            path.moveTo(stem_x, bottom)
            path.cubicTo(
                stem_x + 1.45, bottom - 0.45,
                stem_x + 1.35, bottom - 1.35,
                stem_x + 0.42, bottom - 1.82,
            )
        painter.drawPath(path)


def _paint_music(
    example: MusicExample, layout: dict, s: float, color: QColor,
) -> tuple[QImage, float, float]:
    height_units = layout["max_y"] - layout["min_y"]
    logical_width = max(0.1, layout["width"] * s)
    logical_height = max(0.1, height_units * s)
    width_px = max(1, int(math.ceil(logical_width * _SUPERSAMPLE)))
    height_px = max(1, int(math.ceil(logical_height * _SUPERSAMPLE)))
    image = QImage(
        width_px, height_px, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(QColor(0, 0, 0, 0))
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
    painter.scale(s * _SUPERSAMPLE, s * _SUPERSAMPLE)
    painter.translate(0.0, -layout["min_y"])
    _draw_staff(painter, layout, color)
    _draw_clef_and_meter(painter, example, layout, color)
    for measure in layout["measures"]:
        bar_x = measure.get("bar_x")
        if bar_x is None:
            continue
        pen = QPen(color, 0.10)
        pen.setCapStyle(Qt.PenCapStyle.FlatCap)
        painter.setPen(pen)
        painter.drawLine(QPointF(bar_x, 0.0), QPointF(bar_x, 4.0))
    for measure in layout["measures"]:
        for placed in measure["notes"]:
            _draw_note(painter, placed, color)
    painter.end()
    return image, logical_width, logical_height


def _canonical_key(example: MusicExample) -> str:
    return example_to_token(example)


def render_music_image(
    source: str | MusicExample, *, font_px: float, color: QColor,
    max_width: float | None = None,
) -> tuple[QImage, float, float] | None:
    """Render a parsed music example; returns (image, width, height)."""
    example = parse_music_body(source) if isinstance(source, str) else source
    if example is None or not example.has_notes:
        return None
    font_px = max(8.0, float(font_px or 12.0))
    max_width = float(max_width) if max_width and max_width > 80 else 0.0
    cache_key = (
        _canonical_key(example), round(font_px, 1), color.name(),
        int(max_width),
    )
    cached = _IMAGE_CACHE.get(cache_key)
    if cached is not None:
        _IMAGE_CACHE.move_to_end(cache_key)
        return cached
    try:
        layout = _layout(example)
        width_units = layout["width"]
        height_units = layout["max_y"] - layout["min_y"]
        s = max(2.4, min(6.0, font_px * 0.21))
        if max_width:
            s = min(s, max_width / width_units)
        max_height = max(34.0, font_px * 2.5)
        if height_units > 0:
            s = min(s, max_height / height_units)
        s = max(1.6, s)
        result = _paint_music(example, layout, s, color)
    except Exception:
        return None
    _IMAGE_CACHE[cache_key] = result
    _IMAGE_CACHE.move_to_end(cache_key)
    while len(_IMAGE_CACHE) > 200:
        _IMAGE_CACHE.popitem(last=False)
    return result


def insert_music_images(
    document, *, font_px: float, color: QColor,
    max_width: float | None = None,
) -> int:
    """Replace canonical ``CAPIO-MUSIC`` code blocks with engraved images.

    Blocks stay flagged as code fences so speech and highlight keep skipping
    them; only their visible body and code background change.
    """
    blocks = []
    block = document.begin()
    while block.isValid():
        if block.blockFormat().hasProperty(
            QTextFormat.Property.BlockCodeFence
        ):
            text = block.text().strip()
            if text.upper().startswith(MUSIC_TOKEN_PREFIX + ":"):
                blocks.append(block)
        block = block.next()
    inserted = 0
    for block in blocks:
        token = block.text().strip()
        rendered = render_music_image(
            token, font_px=font_px, color=color, max_width=max_width)
        if rendered is None:
            continue
        image, width, height = rendered
        name = f"capio-music-{inserted}-{block.position()}"
        document.addResource(
            QTextDocument.ResourceType.ImageResource, QUrl(name), image)
        cursor = QTextCursor(block)
        cursor.movePosition(QTextCursor.MoveOperation.StartOfBlock)
        cursor.movePosition(
            QTextCursor.MoveOperation.EndOfBlock,
            QTextCursor.MoveMode.KeepAnchor,
        )
        cursor.removeSelectedText()
        image_format = QTextImageFormat()
        image_format.setName(name)
        image_format.setWidth(width)
        image_format.setHeight(height)
        image_format.setProperty(QTextFormat.Property.UserProperty, "")
        cursor.insertImage(image_format)
        block_format = block.blockFormat()
        block_format.clearBackground()
        block_format.setProperty(QTextFormat.Property.BlockCodeFence, True)
        block_format.setLeftMargin(0)
        block_format.setRightMargin(0)
        block_format.setTopMargin(max(2.0, font_px * 0.16))
        block_format.setBottomMargin(max(2.0, font_px * 0.16))
        block_format.setAlignment(Qt.AlignmentFlag.AlignLeft)
        block_format.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        QTextCursor(block).setBlockFormat(block_format)
        inserted += 1
    return inserted
