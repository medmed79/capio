"""Compact Edge-TTS voice picker used by the reader toolbar.

The translation popup owns its own ♫ voice button. This widget is the same
control for the main reader toolbar, where it chooses the voice the Chat
panel reads aloud with. The Edge voice catalogue (and the speech stack) is
imported lazily when the menu is first opened, so starting the app never pays
that import cost just to show a toolbar button.
"""
from __future__ import annotations

import logging
import re

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtWidgets import QApplication, QToolButton

log = logging.getLogger("harmony_translator.ui.voice_menu")

# Top-level language submenu order, kept in sync with
# popup/translate_popup.py's voice menu.
LANGUAGE_ORDER = (
    "Fr", "Ar", "It", "En", "De", "Es", "Ru", "Pt", "Ja", "Ko", "Zh", "Hi",
)


def voice_country_name(voice: dict, locale: str) -> str:
    """Country/region label for an Edge voice, from its FriendlyName."""
    friendly_name = voice.get("FriendlyName")
    if isinstance(friendly_name, str):
        match = re.search(r"\(([^()]*)\)\s*$", friendly_name)
        if match:
            return match.group(1)
    return locale.partition("-")[2].upper() or locale


def group_edge_voices(voices, preferred_codes):
    """Group raw Edge voice dicts by language then country.

    Returns ``(grouped, multilingual)`` where each level is an ordered-by-name
    mapping of country -> voice list. Malformed entries are skipped.
    """
    grouped: dict[str, dict[str, list[dict]]] = {}
    multilingual: dict[str, list[dict]] = {}
    for voice in voices or []:
        short_name = voice.get("ShortName")
        locale = voice.get("Locale")
        if not isinstance(short_name, str) or not isinstance(locale, str):
            continue
        language, separator, _region = locale.partition("-")
        if not separator:
            continue
        country = voice_country_name(voice, locale)
        if "multilingual" in short_name.casefold():
            multilingual.setdefault(country, []).append(voice)
        if language.casefold() in preferred_codes:
            grouped.setdefault(language.title(), {}).setdefault(
                country, []).append(voice)
    return grouped, multilingual


class VoiceMenuButton(QToolButton):
    """A compact ♫ toolbar button with the grouped Edge voice menu."""

    voiceSelected = Signal(str, str)  # ShortName, friendly label

    def __init__(self, settings_provider, parent=None) -> None:
        super().__init__(parent)
        self._settings_provider = settings_provider
        self._voice_actions: list = []
        self._worker = None
        self._loaded = False
        self._display_names: dict[str, str] = {}

        self.setObjectName("mainVoiceButton")
        self.setText("♫")
        # Match the compact ◀ / ▶ page buttons in the reader toolbar.
        self.setFixedWidth(34)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(self._initial_tooltip())
        self.clicked.connect(self._show_menu)

        # Owned QMenu shown manually (like the popup's voice button) so Qt does
        # not add a second menu-indicator arrow beside the ♫ glyph.
        from PySide6.QtWidgets import QMenu

        self._menu = QMenu(self)
        self._menu.aboutToShow.connect(self._refresh_checks)

    # ------------------------------------------------------------------ state
    def _settings(self) -> dict:
        provider = self._settings_provider
        settings = provider() if callable(provider) else None
        return settings if isinstance(settings, dict) else {}

    def _current_voice(self) -> str:
        voice = self._settings().get("speech_voice")
        return voice if isinstance(voice, str) and voice else ""

    def _initial_tooltip(self) -> str:
        voice = self._current_voice()
        return f"Voice: {voice}" if voice else "Choose reading voice"

    def _update_tooltip(self, label: str) -> None:
        self.setToolTip(f"Voice: {label}")

    # ------------------------------------------------------------------ menu
    def _show_menu(self) -> None:
        self._ensure_loaded()
        menu = self._menu
        menu.adjustSize()
        position = self.mapToGlobal(QPoint(0, self.height()))
        screen = self.screen() or QApplication.primaryScreen()
        if screen is not None:
            available = screen.availableGeometry()
            if position.x() + menu.width() > available.right():
                position.setX(max(
                    available.left(),
                    available.right() - menu.width()))
            if position.y() + menu.height() > available.bottom():
                above = self.mapToGlobal(QPoint(0, -menu.height()))
                position.setY(max(available.top(), above.y()))
        menu.popup(position)

    def _ensure_loaded(self) -> None:
        if self._worker is not None or self._loaded:
            return
        self._menu.clear()
        loading = self._menu.addAction("Loading voices…")
        loading.setEnabled(False)
        try:
            from popup.speech_worker import VoiceListWorker
        except Exception as error:  # pragma: no cover - missing edge-tts
            self._on_failed(str(error))
            return
        self._worker = VoiceListWorker(self)
        self._worker.voices_ready.connect(self._on_voices_ready)
        self._worker.failed.connect(self._on_failed)
        self._worker.finished.connect(self._on_worker_finished)
        self._worker.start()

    def _on_voices_ready(self, voices: list) -> None:
        from popup.speech_worker import EDGE_TTS_PREFERRED_LANGUAGE_CODES

        grouped, multilingual = group_edge_voices(
            voices, EDGE_TTS_PREFERRED_LANGUAGE_CODES)
        if not grouped and not multilingual:
            self._on_failed("The voice list did not contain usable voices.")
            return
        self._loaded = True
        self._menu.clear()
        self._voice_actions = []
        current = self._current_voice()

        for language in LANGUAGE_ORDER:
            countries = grouped.get(language)
            if not countries:
                continue
            language_menu = self._menu.addMenu(language)
            self._populate_countries(language_menu, countries, current)

        if multilingual:
            self._menu.addSeparator()
            multilingual_menu = self._menu.addMenu("Multilingual")
            self._populate_countries(multilingual_menu, multilingual, current)

        if current in self._display_names:
            self._update_tooltip(self._display_names[current])
        self._refresh_checks()

    def _populate_countries(self, parent_menu, countries, current) -> None:
        for country in sorted(countries):
            country_menu = parent_menu.addMenu(country)
            voices = sorted(
                countries[country],
                key=lambda item: str(
                    item.get("FriendlyName") or item.get("ShortName") or ""),
            )
            for voice in voices:
                short_name = voice.get("ShortName")
                if not isinstance(short_name, str):
                    continue
                label = str(voice.get("FriendlyName") or short_name)
                gender = voice.get("Gender")
                if gender:
                    label = f"{label} ({gender})"
                self._display_names[short_name] = label
                action = country_menu.addAction(label)
                action.setCheckable(True)
                action.setChecked(short_name == current)
                action.setData(short_name)
                action.triggered.connect(
                    lambda _checked=False, name=short_name, display=label:
                        self._choose(name, display))
                self._voice_actions.append(action)

    def _choose(self, voice: str, display_name: str) -> None:
        settings = self._settings()
        settings["speech_voice"] = voice
        self._update_tooltip(display_name)
        self._refresh_checks()
        self.voiceSelected.emit(voice, display_name)

    def _refresh_checks(self) -> None:
        current = self._current_voice()
        for action in self._voice_actions:
            action.setChecked(action.data() == current)
        if current in self._display_names:
            self._update_tooltip(self._display_names[current])

    def _on_failed(self, error: str) -> None:
        log.warning("Could not load Edge TTS voices: %s", error)
        self._loaded = False
        self._menu.clear()
        failure = self._menu.addAction(f"Could not load voices: {error}")
        failure.setEnabled(False)
        retry = self._menu.addAction("Retry")
        retry.triggered.connect(self._retry)
        self.setToolTip(f"Could not load voices: {error}")

    def _retry(self) -> None:
        self._loaded = False
        self._ensure_loaded()

    def _on_worker_finished(self) -> None:
        worker = self._worker
        if worker is not None:
            self._worker = None
            worker.deleteLater()

    def shutdown(self) -> None:
        """Stop an in-flight voice fetch before the window is destroyed."""
        worker = self._worker
        if worker is not None and worker.isRunning():
            worker.requestInterruption()
            worker.wait(2000)
        self._worker = None
