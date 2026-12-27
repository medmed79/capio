"""Generate the two Windows icons used by the packaged builds.

    .venv\\Scripts\\python.exe tools\\make_icons.py

Produces:
    assets/capio-reader.ico   blue book          (main.py, CapioReader.exe)
    assets/capio-float.ico    orange book + pointer (main_02.py, CapioFloat.exe)

Two clearly different colours matter here: both shortcuts sit next to each
other in the taskbar and on the desktop, and dark navy vs. dark teal were
indistinguishable at 16 px. The shapes still mirror `_floating_app_icon()` in
main_02.py (that function is the fallback used when no .ico is found).

Only Windows/ICO output is needed, so rendering is done offscreen and Pillow
writes the multi-size .ico.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, Qt  # noqa: E402
from PySide6.QtGui import (  # noqa: E402
    QColor, QGuiApplication, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap,
)
from PIL import Image  # noqa: E402

APP_DIR = Path(__file__).resolve().parent.parent
ASSETS = APP_DIR / "assets"
SIZES = (16, 24, 32, 48, 64, 128, 256)

COLORWAYS = {
    "blue": {
        "top": "#4F8DFF",
        "bottom": "#1B3FA8",
        "border": "#C7DBFF",
        "page": "#FFFFFF",
        "lines": "#2563EB",
        "spine": "#2DD4BF",
        "cursor_fill": "#FFFFFF",
        "cursor_edge": "#0B1B3B",
    },
    "orange": {
        "top": "#FFA33C",
        "bottom": "#C2410C",
        "border": "#FFDDB8",
        "page": "#FFFDF9",
        "lines": "#B45309",
        "spine": "#FFF1DC",
        "cursor_fill": "#FFFFFF",
        "cursor_edge": "#7C2D12",
    },
}


def _draw_book(painter: QPainter, colours: dict) -> None:
    background = QPainterPath()
    background.addRoundedRect(12, 12, 232, 232, 58, 58)
    gradient = QLinearGradient(24, 20, 232, 236)
    gradient.setColorAt(0, QColor(colours["top"]))
    gradient.setColorAt(1, QColor(colours["bottom"]))
    painter.fillPath(background, gradient)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(QPen(QColor(255, 255, 255, 70), 3))
    painter.drawPath(background)

    left_page = QPainterPath()
    left_page.moveTo(54, 74)
    left_page.cubicTo(79, 72, 108, 78, 128, 94)
    left_page.lineTo(128, 190)
    left_page.cubicTo(105, 173, 79, 168, 54, 174)
    left_page.closeSubpath()

    right_page = QPainterPath()
    right_page.moveTo(202, 74)
    right_page.cubicTo(177, 72, 148, 78, 128, 94)
    right_page.lineTo(128, 190)
    right_page.cubicTo(151, 173, 177, 168, 202, 174)
    right_page.closeSubpath()

    painter.setPen(QPen(QColor(colours["border"]), 3))
    painter.setBrush(QColor(colours["page"]))
    painter.drawPath(left_page)
    painter.drawPath(right_page)

    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(QPen(QColor(colours["lines"]), 5, Qt.PenStyle.SolidLine,
                        Qt.PenCapStyle.RoundCap))
    for y in (119, 141, 163):
        painter.drawLine(72, y, 108, y + 2)
        painter.drawLine(148, y + 2, 184, y)

    painter.setPen(QPen(QColor(colours["spine"]), 6, Qt.PenStyle.SolidLine,
                        Qt.PenCapStyle.RoundCap))
    painter.drawLine(128, 98, 128, 182)


def _draw_cursor(painter: QPainter, colours: dict) -> None:
    """Small pointer badge: the floating build grabs text from other windows."""
    painter.save()
    painter.translate(148, 146)
    painter.setPen(Qt.PenStyle.NoPen)
    halo = QPainterPath()
    halo.addEllipse(QPointF(54, 54), 58, 58)
    painter.setBrush(QColor(0, 0, 0, 38))
    painter.drawPath(halo)

    pointer = QPainterPath()
    pointer.moveTo(18, 16)
    pointer.lineTo(18, 78)
    pointer.cubicTo(18, 84, 24, 86, 29, 82)
    pointer.lineTo(41, 70)
    pointer.lineTo(53, 96)
    pointer.cubicTo(55, 101, 62, 103, 66, 100)
    pointer.lineTo(74, 96)
    pointer.cubicTo(79, 93, 80, 87, 77, 82)
    pointer.lineTo(65, 58)
    pointer.lineTo(84, 56)
    pointer.cubicTo(91, 55, 93, 47, 88, 42)
    pointer.lineTo(27, 14)
    pointer.cubicTo(23, 11, 18, 12, 18, 16)
    pointer.closeSubpath()

    painter.setPen(QPen(QColor(colours["cursor_edge"]), 5, Qt.PenStyle.SolidLine,
                        Qt.PenCapStyle.RoundCap))
    painter.setBrush(QColor(colours["cursor_fill"]))
    painter.drawPath(pointer)
    painter.restore()


def render(colourway: str, cursor: bool, target: Path) -> None:
    colours = COLORWAYS[colourway]
    pixmap = QPixmap(256, 256)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    _draw_book(painter, colours)
    if cursor:
        _draw_cursor(painter, colours)
    painter.end()

    png_path = target.with_suffix(".png")
    pixmap.save(str(png_path), "PNG")
    with Image.open(png_path) as image:
        image.convert("RGBA").save(
            target,
            format="ICO",
            sizes=[(size, size) for size in SIZES],
        )
    png_path.unlink(missing_ok=True)
    print(f"wrote {target}")


def main() -> int:
    QGuiApplication(sys.argv)
    ASSETS.mkdir(parents=True, exist_ok=True)
    render("blue", False, ASSETS / "capio-reader.ico")
    render("orange", True, ASSETS / "capio-float.ico")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
