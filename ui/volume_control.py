"""Toolbar volume button with a pop-up slider.

Mirrors the Chat reading-speed control: a compact toolbar button opens a
small QMenu panel containing a slider and a live percentage. The widget only
emits the chosen value; the host persists it and applies it to audio outputs.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QMenu,
    QSlider,
    QToolButton,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

VOLUME_MIN = 0
VOLUME_MAX = 100
VOLUME_DEFAULT = 100


def volume_icon(percent: int) -> str:
    """Speaker glyph that reflects the level (muted / low / high)."""
    try:
        value = int(round(float(percent)))
    except (TypeError, ValueError):
        value = VOLUME_DEFAULT
    if value <= 0:
        return "🔇"
    if value < 50:
        return "🔉"
    return "🔊"


class VolumeToolButton(QToolButton):
    """Speaker button; click opens a volume slider pop-up."""

    volumeChanged = Signal(int)

    def __init__(self, volume: int = VOLUME_DEFAULT, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("mainVolumeButton")
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.setFixedWidth(52)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        # The pop-up is the slider panel; hide the default menu arrow so the
        # speaker glyph stays centered like the other compact toolbar icons.
        self.setStyleSheet(
            "QToolButton::menu-indicator { image: none; width: 0; }"
            "QToolButton::menu-button { border: none; width: 0; margin: 0; padding: 0; }"
        )

        self._volume = VOLUME_DEFAULT

        self._menu = QMenu(self)
        self._menu.setObjectName("volumeMenu")

        panel = QWidget(self._menu)
        panel.setObjectName("volumePanel")
        panel.setFixedWidth(224)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(12, 10, 12, 12)
        layout.setSpacing(8)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)
        self._icon_label = QLabel(volume_icon(VOLUME_DEFAULT), panel)
        self._icon_label.setObjectName("volumePanelIcon")
        self._title_label = QLabel("Volume", panel)
        self._title_label.setObjectName("volumePanelTitle")
        self._value_label = QLabel(f"{VOLUME_DEFAULT}%", panel)
        self._value_label.setObjectName("volumePanelValue")
        self._value_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        header.addWidget(self._icon_label)
        header.addWidget(self._title_label)
        header.addStretch(1)
        header.addWidget(self._value_label)
        layout.addLayout(header)

        self._slider = QSlider(Qt.Orientation.Horizontal, panel)
        self._slider.setObjectName("volumeSlider")
        self._slider.setRange(VOLUME_MIN, VOLUME_MAX)
        self._slider.setSingleStep(1)
        self._slider.setPageStep(10)
        self._slider.setAccessibleName("Playback volume slider")
        self._slider.setToolTip("Drag to raise or lower playback volume")
        layout.addWidget(self._slider)

        action = QWidgetAction(self._menu)
        action.setDefaultWidget(panel)
        self._menu.addAction(action)
        self.setMenu(self._menu)

        self._slider.valueChanged.connect(self._on_slider_changed)
        # Initialise without emitting: the host applies the saved value itself.
        self.set_volume(volume)

    def _on_slider_changed(self, value: int) -> None:
        self._volume = int(value)
        self._refresh()
        self.volumeChanged.emit(self._volume)

    def _refresh(self) -> None:
        icon = volume_icon(self._volume)
        self.setText(icon)
        self._icon_label.setText(icon)
        self._value_label.setText(f"{self._volume}%")
        self.setToolTip(f"Playback volume: {self._volume}%")

    def volume(self) -> int:
        return self._volume

    def set_volume(self, value, *, emit: bool = False) -> None:
        try:
            volume = int(round(float(value)))
        except (TypeError, ValueError):
            volume = VOLUME_DEFAULT
        volume = max(VOLUME_MIN, min(VOLUME_MAX, volume))
        self._volume = volume
        self._slider.blockSignals(True)
        self._slider.setValue(volume)
        self._slider.blockSignals(False)
        self._refresh()
        if emit:
            self.volumeChanged.emit(volume)
