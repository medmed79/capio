"""Standalone conversational chat panel for the selected translation model."""
from __future__ import annotations

import logging
from bisect import bisect_right
import re
import time
import unicodedata
from collections.abc import Callable

from PySide6.QtCore import QEvent, QPoint, QTimer, Qt, QUrl, Signal
from PySide6.QtGui import (
    QColor,
    QMouseEvent,
    QFontMetricsF,
    QTextBlockFormat,
    QTextCharFormat,
    QTextCursor,
    QTextDocument,
    QTextFormat,
    QTextImageFormat,
    QWheelEvent,
)
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QScrollBar,
    QSizePolicy,
    QSplitter,
    QSlider,
    QTextBrowser,
    QTextEdit,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)
from ui.context_menu import style_context_menu

from config.settings import (
    DEFAULT_LINE_SPACING, DEFAULT_TRANSLATION_SIDE_MARGIN_PX,
    DEFAULT_TRANSLATION_TOP_BOTTOM_MARGIN_PX, MAX_LINE_SPACING,
    MAX_TRANSLATION_SIDE_MARGIN_PX, MAX_TRANSLATION_TOP_BOTTOM_MARGIN_PX,
    MIN_LINE_SPACING, MIN_TRANSLATION_SIDE_MARGIN_PX,
    MIN_TRANSLATION_TOP_BOTTOM_MARGIN_PX, configure_playback_volume,
)
from popup.chat_worker import ChatWorker
from popup.audio_stream import AudioStreamServer
from popup.math_render import prepare_math_markdown, render_math_image
from popup.speech_temp import create_speech_file, release_speech_file
from popup.speech_worker import (
    ARABIC_VOICE,
    configured_speech_rate, speech_rate_setting_key,
    DEFAULT_SPEECH_RATE,
    SpeechWorker,
    is_no_audio_error,
    learn_latin_pairs,
    normalize_speed,
    python_to_qt_position,
    qt_to_python_position,
    speech_available,
    speech_missing_message,
    speech_start_offset,
    speech_word_span,
    split_highlight_ranges,
    load_joined_speech_cache,
)

log = logging.getLogger("harmony_translator.chat")

# A bubble written with Latin letters (the usual shape of a user question) must
# stay audible when the reply language is Arabic: with ``read_latin_words``
# off, the speech worker drops every Latin word and the read is silent.
_LATIN_LETTER = re.compile(r"[A-Za-z]")

_EXPLANATION_INSTRUCTIONS = {
    "linguistic": (
        "Explain the selected text linguistically. Describe the relevant "
        "grammar, wording, structure, register, and any idiomatic or figurative "
        "language, without adding unrelated detail."
    ),
    "simple": (
        "Explain the selected text in very simple, everyday language. Avoid "
        "technical terms and use a brief example only if it helps."
    ),
    "etymological": (
        "Explain the selected text etymologically, focusing on the origin and "
        "history of its important words. Distinguish reliable facts from "
        "uncertainty and do not invent word origins."
    ),
    "translate_and_explain": (
        "First provide a natural translation of the selected text into the "
        "source language of the passage when known; otherwise translate it "
        "into the configured reply language. Then explain its meaning briefly."
    ),
    "context": (
        "Explain what the selected text means in the context of the current "
        "translation and original passage. You may supplement the passage with "
        "relevant general knowledge or web research. For factual details not "
        "clearly stated in the passage, use Google Search when available and "
        "cite its sources."
    ),
}


def explanation_instruction(style: str) -> str:
    return _EXPLANATION_INSTRUCTIONS[style]


class ChatTranscriptBrowser(QTextBrowser):
    textPositionClicked = Signal(int)
    backgroundPositionClicked = Signal(int)
    refreshRequested = Signal()
    reopenRequested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._click_start = QPoint()
        self._click_had_selection = False
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        self.viewport().setContextMenuPolicy(
            Qt.ContextMenuPolicy.NoContextMenu)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self._click_start = event.position().toPoint()
        self._click_had_selection = self.textCursor().hasSelection()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        super().mouseReleaseEvent(event)
        if event.button() != Qt.MouseButton.LeftButton:
            return
        point = event.position().toPoint()
        if (
            self._click_had_selection
            or self.textCursor().hasSelection()
            or (point - self._click_start).manhattanLength()
            > QApplication.startDragDistance()
            or self.anchorAt(point)
        ):
            return
        document_point = point + QPoint(
            self.horizontalScrollBar().value(),
            self.verticalScrollBar().value(),
        )
        hit_position = self.document().documentLayout().hitTest(
            document_point, Qt.HitTestAccuracy.ExactHit)
        position = self.cursorForPosition(point).position()
        cursor = QTextCursor(self.document())
        cursor.setPosition(position)
        text = cursor.block().text()
        python_position = qt_to_python_position(
            text, cursor.positionInBlock())
        if (
            hit_position < 0
            or python_position >= len(text)
            or text[python_position].isspace()
        ):
            self.backgroundPositionClicked.emit(position)
            return
        self.textPositionClicked.emit(position)


class ChatInputEdit(QPlainTextEdit):
    sendRequested = Signal()

    def keyPressEvent(self, event) -> None:
        if (
            event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
            and not event.modifiers() & Qt.KeyboardModifier.ShiftModifier
        ):
            self.sendRequested.emit()
            return
        super().keyPressEvent(event)


class ChatPanel(QWidget):
    """A general chat that can discuss the latest translated passage."""

    def __init__(
        self,
        settings_provider: Callable[[], dict],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._settings_provider = settings_provider
        self._messages: list[dict[str, str]] = []
        self._entries: list[tuple[str, str]] = []
        self._worker: ChatWorker | None = None
        self._shutting_down = False
        self._translation_context = ""
        self._explanation_selection = ""
        self._translation_entry_index: int | None = None
        # Indexes (into _entries/_messages, append-only lists) holding the
        # currently displayed routed translation, so the next one replaces
        # it instead of piling up. Real Q&A entries are never tracked here.
        self._routed_entry_indexes: set[int] = set()
        self._routed_message_indexes: set[int] = set()
        # Document span of the latest routed translation, for mirroring the
        # popup's word highlight while successive reading speaks it.
        self._routed_speech_text = ""
        self._routed_speech_document_start: int | None = None
        self._routed_excluded_ranges: list[tuple[int, int]] = []
        self._routed_highlight_cursor = 0
        # Raw streamed markdown of a routed translation, shown escaped
        # until the finished translation replaces it with the render.
        self._routed_partial_text = ""
        self._routed_partial_timer = QTimer(self)
        self._routed_partial_timer.setSingleShot(True)
        self._routed_partial_timer.setInterval(30)
        self._routed_partial_timer.timeout.connect(
            self._flush_routed_translation_partial)
        self._speech_excluded_ranges: list[tuple[int, int]] = []
        self._theme_colors: dict[str, str] | None = None
        try:
            self._chat_font_size = float(
                self._settings_provider().get("chat_font_size", 12.0))
        except (TypeError, ValueError):
            self._chat_font_size = 12.0
        self._chat_font_size = min(30.0, max(8.0, self._chat_font_size))
        # Last external (Settings) font values seen, so a Settings change
        # can be adopted without overriding a Ctrl+wheel zoom in the chat.
        try:
            self._font_size_seen = float(
                self._settings_provider().get("font_size", 17) or 17)
        except (TypeError, ValueError):
            self._font_size_seen = 17.0
        _provider_settings = self._settings_provider()
        self._font_families_seen = (
            str(_provider_settings.get("translation_font_arabic", "") or ""),
            str(_provider_settings.get("translation_font_latin", "") or ""),
            str(_provider_settings.get("translation_font", "") or ""),
        )
        self._typography_seen = (
            self._line_spacing(_provider_settings),
            self._translation_side_margin(_provider_settings),
            self._translation_top_bottom_margin(_provider_settings),
        )
        self._speech_worker: SpeechWorker | None = None
        self._speech_prefetch_worker: SpeechWorker | None = None
        self._speech_prefetch_workers: list[SpeechWorker] = []
        # Set by the reader window: invoked when this panel (re)starts
        # playback so popup/successive voices stop instead of overlapping.
        self._speech_started_callback = None
        self._duration_callback = None
        self._request_started_at: float | None = None
        self._speech_stream_server: AudioStreamServer | None = None
        self._speech_playing_stream = False
        self._speech_stream_end_pending = False
        self._speech_last_position_ms = 0
        self._speech_pending_position_ms: int | None = None
        self._speech_pending_source: QUrl | None = None
        self._speech_error: str | None = None
        self._speech_stream_recovered = False
        self._speech_stream_failed = False
        self._speech_stream_recovery_attempts = 0
        self._speech_paths: dict[int, str] = {}
        self._speech_boundaries: dict[int, list[tuple[int, int, int, int]]] = {}
        self._speech_index = 0
        self._speech_document_start: int | None = None
        self._speech_message_start: int | None = None
        self._speech_text = ""
        self._speech_active = False
        self._speech_paused = False
        # Next word to read when Read aloud is pressed after Stop: the
        # transcript position just after the word that was being spoken.
        self._speech_resume_position: int | None = None
        self._speech_resume_message_start: int | None = None
        # While the user wheels / middle-button-scrolls / drag-selects, the
        # spoken-word follow is detached so it never fights the gesture. The
        # highlight keeps painting; the view snaps back to the spoken word on
        # release or once wheel scrolling settles.
        self._speech_follow_suspended = False
        self._last_highlight_cursor: QTextCursor | None = None
        self._speech_follow_resume_timer = QTimer(self)
        self._speech_follow_resume_timer.setSingleShot(True)
        # Long enough to browse/read after the last wheel notch or pointer
        # movement; the view snaps back to the spoken word after this idle gap.
        self._speech_follow_resume_timer.setInterval(2000)
        self._speech_follow_resume_timer.timeout.connect(
            self._resume_speech_follow)
        self._speech_rate = self._configured_speech_rate(
            self._settings_provider())
        # Translucent yellow wash (like a highlighter / Photoshop multiply
        # layer): the word's own glyph colors stay on top and readable on
        # both light and dark themes, instead of an opaque fill hiding them.
        self._speech_highlight_background = QColor(255, 241, 118, 80)
        self._speech_highlight_foreground = QColor("#222831")

        self.setObjectName("standaloneChatPanel")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 10)
        layout.setSpacing(6)

        self.clear_button = QPushButton("New chat")
        self.clear_button.setObjectName("newChatButton")
        self.clear_button.setFixedHeight(44)
        self.clear_button.clicked.connect(self.clear_chat)
        self.explain_button = QPushButton("Explain")
        self.explain_button.setObjectName("explainSelectionButton")
        self.explain_button.setFixedHeight(44)
        self.explain_button.setToolTip(
            "Explain the selected text, or the current translation")
        self.explain_button.setEnabled(False)
        self.explain_button.clicked.connect(
            lambda: self.explain_selection())
        self.read_aloud_button = QPushButton("Read aloud")
        self.read_aloud_button.setObjectName("chatReadAloud")
        self.read_aloud_button.setFixedHeight(44)
        self.read_aloud_button.setToolTip(
            "Read the latest chat response aloud")
        self.read_aloud_button.clicked.connect(self._read_latest_chat_aloud)
        self.stop_speech_button = QPushButton("Stop")
        self.stop_speech_button.setObjectName("chatStopSpeech")
        self.stop_speech_button.setFixedHeight(44)
        self.stop_speech_button.clicked.connect(self._stop_speech)
        self.stop_speech_button.setEnabled(False)
        self.speed_button = QPushButton(self)
        self.speed_button.setObjectName("chatReadingSpeed")
        self.speed_button.setFixedHeight(44)
        self.speed_menu = QMenu(self)
        self.speed_button.clicked.connect(self._show_speed_menu)
        self._build_speed_menu()
        self._chat_action_buttons = (
            self.speed_button,
            self.read_aloud_button,
            self.stop_speech_button,
            self.explain_button,
            self.clear_button,
        )

        self.context_notice = QLabel()
        self.context_notice.setObjectName("chatContextNotice")
        self.context_notice.setWordWrap(True)
        self.context_notice.hide()
        layout.addWidget(self.context_notice)

        self.input_splitter = QSplitter(Qt.Orientation.Vertical, self)
        self.input_splitter.setObjectName("standaloneChatSplitter")
        self.input_splitter.setChildrenCollapsible(False)
        self.input_splitter.setHandleWidth(6)

        chat_content = QWidget(self.input_splitter)
        chat_content_layout = QVBoxLayout(chat_content)
        chat_content_layout.setContentsMargins(0, 0, 0, 0)
        chat_content_layout.setSpacing(6)
        self.chat_actions_scroll = QScrollArea(chat_content)
        self.chat_actions_scroll.setObjectName("chatActionsScroll")
        self.chat_actions_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.chat_actions_scroll.setFixedHeight(64)
        self.chat_actions_scroll.setWidgetResizable(True)
        self.chat_actions_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.chat_actions_scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.chat_actions_scroll.setStyleSheet("""
            QScrollArea#chatActionsScroll {
                background-color: transparent;
                border: none;
            }
        """)
        self.chat_actions_widget = QWidget()
        self.chat_actions_widget.setObjectName("chatActionsContainer")
        self.chat_actions_layout = QHBoxLayout(self.chat_actions_widget)
        self.chat_actions_layout.setContentsMargins(0, 0, 0, 0)
        self.chat_actions_layout.setSpacing(2)
        for button in self._chat_action_buttons:
            button.setSizePolicy(
                QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            self.chat_actions_layout.addWidget(button, 1)
        self.chat_actions_scroll.setWidget(self.chat_actions_widget)
        self.transcript = ChatTranscriptBrowser(self)
        self.transcript.setObjectName("standaloneChatTranscript")
        self.transcript.setOpenExternalLinks(True)
        self.transcript.textPositionClicked.connect(
            self._on_transcript_position_clicked)
        self.transcript.backgroundPositionClicked.connect(
            self._on_transcript_background_clicked)
        chat_content_layout.addWidget(self.transcript, 1)
        chat_content_layout.addWidget(self.chat_actions_scroll)
        self.input_splitter.addWidget(chat_content)

        self.composer_widget = QWidget(self.input_splitter)
        composer = QHBoxLayout(self.composer_widget)
        composer.setContentsMargins(0, 0, 0, 0)
        composer.setSpacing(8)
        self.input = ChatInputEdit(self)
        self.input.setObjectName("standaloneChatInput")
        self.input.setPlaceholderText(
            "Ask a question… (Enter to send; Shift+Enter for a new line)")
        self.input.setMinimumHeight(64)
        self.input.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        self.input.viewport().setContextMenuPolicy(
            Qt.ContextMenuPolicy.NoContextMenu)
        self.input.sendRequested.connect(self.send_message)
        composer.addWidget(self.input, 1)
        self.send_button = QPushButton("Send")
        self.send_button.setObjectName("standaloneChatSend")
        self.send_button.setFixedHeight(40)
        self.send_button.clicked.connect(self.send_message)
        composer.addWidget(self.send_button)
        self.input_splitter.addWidget(self.composer_widget)
        self.input_splitter.setStretchFactor(0, 1)
        self.input_splitter.setStretchFactor(1, 0)
        self.input_splitter.setSizes([300, 96])
        layout.addWidget(self.input_splitter, 1)
        self._context_menu_target: QTextEdit | QPlainTextEdit | None = None
        self._context_menu = self._create_context_menu()
        self._compact_chat_actions: bool | None = None
        for widget in (
            self, self.transcript, self.transcript.viewport(),
            self.input, self.input.viewport(),
        ):
            widget.installEventFilter(self)
        # Deliver no-button hover moves too, so the idle snap-back can stay
        # deferred while the user moves the pointer over the transcript.
        self.transcript.viewport().setMouseTracking(True)
        self._audio_output = QAudioOutput(self)
        configure_playback_volume(self._audio_output)
        self._player = QMediaPlayer(self)
        self._player.setAudioOutput(self._audio_output)
        self._player.setPlaybackRate(self._speech_rate)
        self._player.positionChanged.connect(self._update_speech_highlight)
        self._player.mediaStatusChanged.connect(
            self._on_speech_media_status_changed)
        self._player.errorOccurred.connect(self._on_speech_player_error)
        self._font_size_save_timer = QTimer(self)
        self._font_size_save_timer.setSingleShot(True)
        self._font_size_save_timer.setInterval(500)
        self._font_size_save_timer.timeout.connect(
            self._save_chat_font_size)
        self._speech_rate_save_timer = QTimer(self)
        self._speech_rate_save_timer.setSingleShot(True)
        self._speech_rate_save_timer.setInterval(400)
        self._speech_rate_save_timer.timeout.connect(
            self._save_speech_rate)
        self._streaming_response = ""
        self._rendered_streaming_response = ""
        self._streaming_active = False
        self._streaming_final_answer: str | None = None
        self._streaming_timer = QTimer(self)
        self._streaming_timer.setInterval(30)
        self._streaming_timer.timeout.connect(
            self._render_next_stream_piece)
        self._update_context_notice()
        self._apply_chat_font_size()
        self._update_chat_action_layout()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._update_chat_action_layout()

    def hideEvent(self, event) -> None:
        if self._font_size_save_timer.isActive():
            self._font_size_save_timer.stop()
            self._save_chat_font_size()
        super().hideEvent(event)

    def _update_chat_action_layout(self) -> None:
        compact = self.width() < 380
        if compact == self._compact_chat_actions:
            return
        self._compact_chat_actions = compact

        if compact:
            self.speed_button.setText(
                f"{self._speech_rate:.1f}x")
            self.read_aloud_button.setText("Read")
            self.stop_speech_button.setText("Stop")
            self.explain_button.setText("Explain")
            self.clear_button.setText("New chat")
            self.chat_actions_layout.setSpacing(2)
        else:
            self.read_aloud_button.setText("Read aloud")
            self.stop_speech_button.setText("Stop")
            self.explain_button.setText("Explain")
            self.clear_button.setText("New chat")
            self.chat_actions_layout.setSpacing(2)
        self._fit_chat_action_buttons()

    def _fit_chat_action_buttons(self) -> None:
        for button in self._chat_action_buttons:
            button.setMinimumWidth(0)
            button.setMaximumWidth(16777215)
            button.setSizePolicy(
                QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.chat_actions_widget.updateGeometry()

    def set_translation_context(self, translated_text: str) -> None:
        self._translation_context = translated_text.strip()
        self._update_context_notice()
        self._update_explain_button_state()

    def set_explanation_selection(self, selected_text: str) -> None:
        self._explanation_selection = selected_text.strip()
        self._update_explain_button_state()

    # -- translations routed here instead of the popup window ----------------
    # The reader's "Chat Tr." toggle keeps the popup hidden and mirrors each
    # finished translation into the transcript as its own entry, so follow-up
    # questions already have the source/translation pair in their history.
    # Only the latest routed translation is kept: a new one first forgets the
    # previous routed entries/messages, leaving real Q&A untouched.

    def _forget_routed_translations(self) -> None:
        if self._routed_entry_indexes:
            self._entries = [
                entry for position, entry in enumerate(self._entries)
                if position not in self._routed_entry_indexes
            ]
        if self._routed_message_indexes:
            self._messages = [
                message for position, message in enumerate(self._messages)
                if position not in self._routed_message_indexes
            ]
        self._routed_entry_indexes.clear()
        self._routed_message_indexes.clear()
        self._routed_speech_text = ""
        self._routed_speech_document_start = None
        self._routed_excluded_ranges = []
        self._translation_entry_index = None

    def _append_routed(
        self, entry: tuple[str, str], message: dict[str, str] | None = None,
    ) -> None:
        self._entries.append(entry)
        self._routed_entry_indexes.add(len(self._entries) - 1)
        if message is not None:
            self._messages.append(message)
            self._routed_message_indexes.add(len(self._messages) - 1)

    def _track_routed_source_message(self, source: str) -> None:
        """Keep a routed source in model context without displaying it.

        A routed translation is a document in the chat window, not a
        question: showing the source as a "You" entry made a full-page
        translation look like the user had asked about the whole page
        and the model had answered. Explanations still use real user
        entries via ``_send_question``.
        """
        if not source.strip():
            return
        self._messages.append({"role": "user", "content": source})
        self._routed_message_indexes.add(len(self._messages) - 1)

    def show_translation_pending(self, source_text: str = "") -> None:
        self._routed_partial_timer.stop()
        self._routed_partial_text = ""
        self._cancel_routed_speech_prefetch()
        self._forget_routed_translations()
        self._routed_speech_text = ""
        self._routed_speech_document_start = None
        self._routed_excluded_ranges = []
        self._stop_speech()
        source = source_text.strip()
        if source:
            self._track_routed_source_message(source)
        self._append_routed(("translation-pending", "Translating…"))
        self._translation_entry_index = len(self._entries) - 1
        self._render()

    def show_translation_partial(self, text: str) -> None:
        """Show streamed markdown raw, mirroring the popup's first pass.

        The pending routed entry becomes a ``translation-streaming`` entry
        whose text is escaped in ``_render`` so the ``###``/``**``/fence
        markers stay visible; ``show_translation`` then replaces it with
        the finished render. Renders are coalesced on a short timer.
        """
        if not text:
            return
        index = self._translation_entry_index
        if (
            index is None
            or not (0 <= index < len(self._entries))
            or self._entries[index][0] not in {
                "translation-pending", "translation-streaming",
            }
        ):
            # No placeholder yet (e.g. a reused popup on the next page):
            # start a fresh routed entry the final translation replaces.
            self._forget_routed_translations()
            self._append_routed(("translation-streaming", text))
            self._translation_entry_index = len(self._entries) - 1
        else:
            self._entries[index] = ("translation-streaming", text)
        self._routed_partial_text = text
        self._routed_partial_timer.start()

    def _flush_routed_translation_partial(self) -> None:
        index = self._translation_entry_index
        if (
            index is not None
            and 0 <= index < len(self._entries)
            and self._entries[index][0] == "translation-streaming"
        ):
            self._render()

    def show_translation(
        self, source_text: str, translated_text: str, badge: str = "",
        *, prefetch_speech: bool = True,
    ) -> None:
        translated = translated_text.strip()
        if not translated:
            return
        self._routed_partial_timer.stop()
        self._routed_partial_text = ""
        self.set_translation_context(translated)
        # The model badge stays out of the chat transcript entirely (the
        # main window already shows model/usage in its readout).
        content = translated
        index = self._translation_entry_index
        if index is not None and 0 <= index < len(self._entries):
            self._entries[index] = ("translation", content)
        else:
            # No placeholder (e.g. automatic next page reusing the popup):
            # drop the previous routed translation before appending this one.
            self._forget_routed_translations()
            source = source_text.strip()
            if source:
                self._track_routed_source_message(source)
            self._append_routed(("translation", content))
        self._translation_entry_index = None
        self._messages.append({"role": "assistant", "content": translated})
        self._routed_message_indexes.add(len(self._messages) - 1)
        self._render()
        self._capture_routed_translation_span()
        # _render follows the tail (for streaming); a finished translation
        # instead lands on its first line so the reader starts there,
        # not at the last lines the streamed preview scrolled to.
        if self._routed_speech_document_start is not None:
            self._scroll_transcript_position_to_top(
                self._routed_speech_document_start)
        if prefetch_speech:
            self._schedule_routed_speech_prefetch()
        else:
            # Successive reading synthesises/plays this page through the
            # hidden reader popup. Starting the chat panel's own identical
            # prefetch would only add a competing TTS request at the page
            # turn, so drop any stale chat prefetch and stay silent here.
            self._cancel_routed_speech_prefetch()
        self._update_explain_button_state()

    def _schedule_routed_speech_prefetch(self) -> None:
        """Synthesize the routed translation into the disk cache now.

        Clicking the translation (or Read aloud) then plays from cache --
        near-instant -- instead of waiting seconds for a fresh Edge
        synthesis round-trip. Mirrors the popup's own prefetch parameters
        (same voice/rate/language the click handler would use), so the
        cache key matches exactly.
        """
        text = self._routed_speech_text.strip()
        if not text or len(text) > 8000:
            return
        settings = dict(self._settings_provider())
        engine = str(settings.get("speech_engine", "edge"))
        api_key = str(settings.get("gemini_key") or "")
        if not speech_available(engine, api_key):
            return
        self._cancel_routed_speech_prefetch()
        target_language = str(settings.get("target_language", "ar"))
        response_language = str(
            settings.get("chat_reply_language", target_language)
            if settings.get("chat_reply_language_only", False)
            else target_language
        )
        latin_only = bool(
            settings.get("speech_latin_only", False)
            and response_language.casefold().split("-", 1)[0] == "ar"
        )
        configured_voice = settings.get("speech_voice")
        worker = SpeechWorker(
            text,
            self,
            rate=DEFAULT_SPEECH_RATE,
            voice=(
                configured_voice
                if isinstance(configured_voice, str) and configured_voice
                else ARABIC_VOICE
            ),
            automatic_voice=bool(settings.get("automatic_speech_voice", False)),
            target_language=response_language,
            fast=True,
            continuous_stream=True,
            stream_audio=False,
            prefetch_only=True,
            read_latin_words=bool(settings.get("speech_read_latin_words", False)),
            latin_only=latin_only,
            glossary=learn_latin_pairs(text) if latin_only else None,
            engine=engine,
            gemini_api_key=api_key,
            gemini_voice=str(settings.get("gemini_tts_voice") or "Kore"),
        )
        self._speech_prefetch_worker = worker
        self._speech_prefetch_workers.append(worker)
        worker.finished.connect(self._on_routed_speech_prefetch_finished)
        worker.start()

    def _cancel_routed_speech_prefetch(self) -> None:
        worker = self._speech_prefetch_worker
        self._speech_prefetch_worker = None
        if worker is not None and worker.isRunning():
            worker.requestInterruption()

    def _on_routed_speech_prefetch_finished(self) -> None:
        worker = self.sender()
        if not isinstance(worker, SpeechWorker):
            return
        if worker in self._speech_prefetch_workers:
            self._speech_prefetch_workers.remove(worker)
        if worker is self._speech_prefetch_worker:
            self._speech_prefetch_worker = None
        worker.cleanup_output()
        worker.deleteLater()

    @staticmethod
    def _document_segments(blocks):
        """Split transcript blocks into entries by heading or separator.

        Routed translations render bare (no heading/badge), set off only by
        the "---" separator between entries, which Qt shows as one empty
        block. Headed entries (You/Chat/Error) start at their heading; a
        plain run after a separator is its own assistant segment.
        """
        markers = {
            "You": "user",
            "Chat": "assistant",
            "Chat (incomplete)": "incomplete",
            "Error": "error",
        }
        segments = []
        current = None
        for block in blocks:
            text = block.text().strip()
            if text in markers:
                current = {
                    "role": markers[text],
                    "heading": block,
                    "blocks": [],
                }
                segments.append(current)
                continue
            if not text:
                current = None
                continue
            if current is None:
                current = {"role": "assistant", "heading": None, "blocks": []}
                segments.append(current)
            current["blocks"].append(block)
        return [s for s in segments if s["blocks"]]

    @classmethod
    def _transcript_blocks(cls, document):
        blocks = []
        block = document.begin()
        while block.isValid():
            blocks.append(block)
            block = block.next()
        return blocks

    def _capture_routed_translation_span(self) -> None:
        """Remember where the latest routed translation sits in the document.

        The popup highlights by document offsets; mapping them onto this
        transcript needs the document position of the translation's first
        block and the exact block text the offsets count over. Routed
        translations are the heading-less segments.
        """
        self._routed_speech_text = ""
        self._routed_speech_document_start = None
        self._routed_excluded_ranges = []
        blocks = self._transcript_blocks(self.transcript.document())
        plain = [
            segment for segment in self._document_segments(blocks)
            if segment["heading"] is None
        ]
        if not plain:
            return
        collected = plain[-1]["blocks"]
        self._routed_speech_document_start = collected[0].position()
        self._routed_highlight_cursor = 0
        # Same-length blanking as _speech_block_text: routed prefetch and
        # highlight offsets see code blocks as spaces, like the popup.
        speech_texts = []
        excluded_locals = []
        for block in collected:
            text, excluded = self._speech_block_info(block)
            speech_texts.append(text)
            excluded_locals.append(excluded)
        self._routed_speech_text = "\n".join(speech_texts)
        self._routed_excluded_ranges = self._speech_excluded_offsets(
            speech_texts, excluded_locals, 0, len(speech_texts) - 1,
            0, len(self._routed_speech_text))

    @staticmethod
    def _anchored_search_pattern(needle: str) -> re.Pattern:
        prefix = r"(?<!\w)" if re.match(r"\w", needle) else ""
        suffix = r"(?!\w)" if re.search(r"\w$", needle) else ""
        return re.compile(prefix + re.escape(needle) + suffix)

    @classmethod
    def _find_anchored(cls, text: str, needle: str, start: int = 0) -> int:
        """First whole-word occurrence of ``needle`` at/after ``start``."""
        if not needle:
            return -1
        match = cls._anchored_search_pattern(needle).search(text, start)
        return match.start() if match else -1

    @classmethod
    def _find_anchored_nearest(
            cls, text: str, needle: str, target: int) -> int:
        """Whole-word occurrence of ``needle`` closest to ``target``."""
        if not needle:
            return -1
        best = -1
        best_distance = None
        for match in cls._anchored_search_pattern(needle).finditer(text):
            distance = abs(match.start() - target)
            if best_distance is None or distance < best_distance:
                best, best_distance = match.start(), distance
        return best

    def _anchor_routed_word(
            self, text: str, word: str, start: int, end: int,
    ) -> tuple[int, int, int]:
        """Locate the spoken ``word`` inside the routed translation text.

        Chat and popup renderings differ in length around math/code, so raw
        offsets drift after the first example: highlights arrive in reading
        order, so the first whole-word occurrence at/after the previous
        highlighted word is taken -- repeated words ("accord", "les"...)
        advance occurrence by occurrence instead of snapping back. When the
        popup restarts or jumps (re-reading from the top, clicking a word),
        the occurrence nearest the popup offset is used instead of an
        unrelated earlier match. A word that straddles a blanked example
        (the popup text carries the placeholder, this text has spaces) is
        anchored token by token, and the caller splits the resulting range
        around the example so it is never painted.
        """
        cursor = self._routed_highlight_cursor
        whole = word.strip()
        if whole:
            found = self._find_anchored(text, whole, cursor)
            if found == -1:
                found = self._find_anchored_nearest(text, whole, start)
            if found != -1:
                return found, found + len(whole), found + len(whole)
        tokens = re.findall(r"\w+", word)
        if not tokens:
            return start, end, cursor
        first = self._find_anchored(text, tokens[0], cursor)
        if first == -1:
            first = self._find_anchored_nearest(text, tokens[0], start)
        if first == -1:
            return start, end, cursor
        token_end = first + len(tokens[0])
        for token in tokens[1:]:
            found = self._find_anchored(text, token, token_end)
            if found == -1:
                break
            token_end = found + len(token)
        return first, token_end, token_end

    def _center_cursor_in_transcript(self, cursor: QTextCursor) -> None:
        """Scroll so the cursor sits at the viewport's vertical center.

        During a read the spoken word stays in the middle of the chat
        window and the text flows past it; near the start/end of the
        document the scrollbar range clamps and the word sits as close
        to the center as the content allows.

        While the user is actively scrolling or selecting, the forced scroll
        is paused (``_speech_follow_suspended``) so it cannot fight the
        gesture; the latest highlight cursor is remembered for the snap-back.
        """
        self._last_highlight_cursor = QTextCursor(cursor)
        # A live user selection takes priority: never yank the view while the
        # user is reading a chosen range, even if follow was resumed by a timer.
        if (self._speech_follow_suspended
                or self.transcript.textCursor().hasSelection()):
            return
        viewport = self.transcript.viewport()
        target = self.transcript.cursorRect(cursor)
        offset = viewport.rect().center().y() - target.center().y()
        if offset:
            scrollbar = self.transcript.verticalScrollBar()
            scrollbar.setValue(scrollbar.value() - offset)

    def _begin_speech_follow_interaction(self) -> None:
        """Detach auto-centering for a press/drag or wheel gesture."""
        self._speech_follow_suspended = True
        self._speech_follow_resume_timer.stop()

    def _note_speech_wheel_scroll(self) -> None:
        """Keep follow detached while wheel events arrive; snap when idle."""
        self._speech_follow_suspended = True
        self._poke_speech_follow_idle()

    def _poke_speech_follow_idle(self) -> None:
        """Restart the idle window after a wheel notch or pointer movement."""
        self._speech_follow_resume_timer.start()

    def _schedule_speech_follow_resume(self) -> None:
        """Left-drag selection release: finish selection/click, then snap."""
        QTimer.singleShot(120, self._resume_speech_follow)

    def _resume_speech_follow(self) -> None:
        """Re-attach follow and return the view to the spoken word.

        An active text selection keeps the view detached: the user may still be
        reading the chosen range. The next click that clears the selection
        schedules another resume, at which point the snap-back happens.
        """
        if self.transcript.textCursor().hasSelection():
            self._speech_follow_suspended = True
            return
        self._speech_follow_suspended = False
        cursor = self._last_highlight_cursor
        if cursor is None:
            return
        if self._speech_active or bool(self._routed_speech_text):
            self._center_cursor_in_transcript(cursor)

    def _scroll_transcript_position_to_top(self, position: int) -> None:
        """Place a document position at the top of the transcript viewport."""
        document = self.transcript.document()
        cursor = QTextCursor(document)
        cursor.setPosition(
            max(0, min(position, document.characterCount() - 1)))
        rect = self.transcript.cursorRect(cursor)
        scrollbar = self.transcript.verticalScrollBar()
        scrollbar.setValue(scrollbar.value() + rect.y())

    def highlight_routed_speech_range(
            self, start: int, end: int, word: str = "") -> None:
        """Mirror the popup's spoken-word highlight onto the translation."""
        if self._routed_speech_document_start is None or not self._routed_speech_text:
            return
        if self._speech_active:
            return  # this panel's own read owns the highlight
        text = self._routed_speech_text
        start = max(0, min(int(start), len(text)))
        end = max(start, min(int(end), len(text)))
        if word:
            start, end, self._routed_highlight_cursor = (
                self._anchor_routed_word(text, word, start, end))
        # Split around blanked examples so a multi-word boundary never
        # paints the music placeholder sitting between two spoken words.
        selections = []
        for piece_start, piece_end in split_highlight_ranges(
            start, end, self._routed_excluded_ranges
        ):
            cursor = QTextCursor(self.transcript.document())
            cursor.setPosition(
                self._routed_speech_document_start
                + python_to_qt_position(text, piece_start))
            cursor.setPosition(
                self._routed_speech_document_start
                + python_to_qt_position(text, piece_end),
                QTextCursor.MoveMode.KeepAnchor)
            selection = QTextEdit.ExtraSelection()
            selection.cursor = cursor
            text_format = QTextCharFormat()
            text_format.setBackground(self._speech_highlight_background)
            # No foreground override: glyphs keep their own colors over the
            # translucent wash, so light text stays readable on dark themes
            # and colored spans (links/code) keep their color.
            selection.format = text_format
            selections.append(selection)
        self.transcript.setExtraSelections(selections)
        if selections:
            self._center_cursor_in_transcript(selections[0].cursor)

    def clear_routed_speech_highlight(self) -> None:
        if self._speech_active:
            return
        self._routed_speech_text = ""
        self._routed_speech_document_start = None
        self._routed_excluded_ranges = []
        self.transcript.setExtraSelections([])

    def show_translation_failed(self, error: str) -> None:
        self._routed_partial_timer.stop()
        self._routed_partial_text = ""
        index = self._translation_entry_index
        self._translation_entry_index = None
        if index is not None and 0 <= index < len(self._entries):
            self._entries[index] = ("error", error)
        else:
            self._forget_routed_translations()
            self._append_routed(("error", error))
        self._render()
        self._update_explain_button_state()

    def _update_explain_button_state(self) -> None:
        self.explain_button.setEnabled(
            bool(self._explanation_selection or self._translation_context)
            and self._worker is None
            and not self._streaming_active
        )

    def _update_context_notice(self) -> None:
        self.context_notice.clear()
        self.context_notice.hide()

    def apply_theme(self, colors: dict[str, str]) -> None:
        self._theme_colors = dict(colors)
        # Speech highlight stays the translucent yellow wash in every theme
        # (the theme selection color was too close to the panel background
        # to see while reading); text-selection colors below still track it.
        self._speech_highlight_background = QColor(255, 241, 118, 80)
        self._speech_highlight_foreground = QColor("#222831")
        selection_text = (
            "#222831" if QColor(colors["selection"]).lightness() >= 128
            else colors["text"]
        )
        self._speech_highlight_foreground = QColor(selection_text)
        style_colors = dict(
            colors,
            selection_text=selection_text,
            chat_font_size=f"{self._chat_font_size:g}",
        )
        for scrollbar in self.findChildren(QScrollBar):
            if scrollbar.orientation() == Qt.Orientation.Horizontal:
                is_actions_bar = (
                    scrollbar is self.chat_actions_scroll.horizontalScrollBar()
                )
                thickness = 4 if is_actions_bar else 10
                radius = 2 if is_actions_bar else 5
                minimum_handle = 18 if is_actions_bar else 24
                geometry = (
                    f"height: {thickness}px; "
                    f"min-width: {minimum_handle}px;"
                )
                orientation = "horizontal"
            else:
                thickness = 10
                radius = 5
                minimum_handle = 24
                geometry = (
                    f"width: {thickness}px; "
                    f"min-height: {minimum_handle}px;"
                )
                orientation = "vertical"
            scrollbar_style = (
                f"QScrollBar:{orientation} {{ {geometry} "
                "background: transparent; margin: 0; }"
                f"QScrollBar::handle:{orientation} {{ "
                f"background: {colors['scroll']}; "
                f"border-radius: {radius}px; }}"
                f"QScrollBar::handle:{orientation}:hover {{ "
                f"background: {colors['scroll_hover']}; }}"
                f"QScrollBar::add-line:{orientation}, "
                f"QScrollBar::sub-line:{orientation} {{ "
                f"{'width' if orientation == 'horizontal' else 'height'}: 0; }}"
            )
            if scrollbar.styleSheet() != scrollbar_style:
                scrollbar.setStyleSheet(scrollbar_style)
        actions_style = """
            QScrollArea#chatActionsScroll {
                background-color: transparent;
                border: none;
            }
            QWidget#chatActionsContainer {
                background-color: %(surface)s;
                border: none;
            }
            QScrollBar:horizontal {
                height: 4px;
                background: transparent;
                margin: 0;
            }
            QScrollBar::handle:horizontal {
                background: %(scroll)s;
                border-radius: 2px;
                min-width: 18px;
            }
            QScrollBar::handle:horizontal:hover {
                background: %(scroll_hover)s;
            }
            QScrollBar::add-line:horizontal,
            QScrollBar::sub-line:horizontal {
                width: 0;
            }
        """ % colors
        if self.chat_actions_scroll.styleSheet() != actions_style:
            self.chat_actions_scroll.setStyleSheet(actions_style)
        button_style = """
            QPushButton#chatReadAloud,
            QPushButton#chatStopSpeech,
            QPushButton#explainSelectionButton,
            QPushButton#newChatButton,
            QPushButton#chatReadingSpeed,
            QPushButton#standaloneChatSend {
                background-color: %(surface)s;
                color: %(text)s;
                border: 1px solid %(border)s;
                border-top-left-radius: 7px;
                border-top-right-radius: 7px;
                border-bottom-left-radius: 7px;
                border-bottom-right-radius: 7px;
                padding: 6px 4px;
                font-size: 15px;
            }
            QPushButton#chatReadAloud:hover,
            QPushButton#chatStopSpeech:hover,
            QPushButton#explainSelectionButton:hover,
            QPushButton#newChatButton:hover,
            QPushButton#chatReadingSpeed:hover,
            QPushButton#standaloneChatSend:hover {
                background-color: %(border)s;
            }
            QPushButton#chatReadAloud:pressed,
            QPushButton#chatStopSpeech:pressed,
            QPushButton#explainSelectionButton:pressed,
            QPushButton#newChatButton:pressed,
            QPushButton#chatReadingSpeed:pressed,
            QPushButton#standaloneChatSend:pressed {
                background-color: %(accent)s;
                color: %(selection_text)s;
            }
            QPushButton#chatReadAloud:disabled,
            QPushButton#chatStopSpeech:disabled,
            QPushButton#explainSelectionButton:disabled,
            QPushButton#newChatButton:disabled,
            QPushButton#chatReadingSpeed:disabled,
            QPushButton#standaloneChatSend:disabled {
                color: %(text)s;
                background-color: %(surface)s;
                border: 1px solid %(border)s;
            }
        """ % style_colors
        panel_style = """
            QWidget#standaloneChatPanel {
                background-color: %(window)s;
                color: %(text)s;
            }
            QLabel#chatContextNotice {
                color: %(muted)s;
                font-size: 12px;
            }
            QTextBrowser#standaloneChatTranscript {
                color: %(text)s;
                border: 1px solid %(border)s;
                border-radius: 8px;
                padding: 0;
                font-size: %(chat_font_size)spt;
                background-color: %(surface)s;
                selection-background-color: %(selection)s;
                selection-color: %(selection_text)s;
            }
            QSplitter#standaloneChatSplitter::handle:vertical {
                /* Transparent: this is the thick bar that sat between the
                   action buttons and the composer. It stays a grab area -
                   the margin is unchanged - and the hover tint still shows
                   it can be dragged. */
                background-color: transparent;
                margin: 2px 0;
            }
            QSplitter#standaloneChatSplitter::handle:vertical:hover {
                background-color: %(accent)s;
            }
            QPlainTextEdit#standaloneChatInput {
                color: %(text)s;
                border: 1px solid %(border)s;
                border-radius: 8px;
                padding: 8px;
                font-size: %(chat_font_size)spt;
                background-color: %(surface)s;
                selection-background-color: %(selection)s;
                selection-color: %(selection_text)s;
            }
        """ % style_colors
        if self.styleSheet() != panel_style:
            self.setStyleSheet(panel_style)
        for button in self._chat_action_buttons + (self.send_button,):
            if not button.isFlat():
                button.setFlat(True)
            if button.styleSheet() != button_style:
                button.setStyleSheet(button_style)

    def eventFilter(self, watched, event) -> bool:
        if watched is self.transcript.viewport():
            event_type = event.type()
            if event_type == QEvent.Type.Wheel and isinstance(event, QWheelEvent):
                # Ctrl+Wheel is font zoom (handled below); plain wheel is the
                # user scrolling, so detach follow until scrolling settles.
                if not (event.modifiers() & Qt.KeyboardModifier.ControlModifier):
                    self._note_speech_wheel_scroll()
            elif event_type == QEvent.Type.MouseButtonPress and isinstance(event, QMouseEvent):
                # Left drag = text selection, middle = auto-scroll/drag.
                if event.button() in (
                        Qt.MouseButton.LeftButton, Qt.MouseButton.MiddleButton):
                    self._begin_speech_follow_interaction()
            elif event_type == QEvent.Type.MouseMove and isinstance(event, QMouseEvent):
                # Hover movement while detached resets the idle window; moves
                # during an active button drag (selection) are ignored.
                if (event.buttons() == Qt.MouseButton.NoButton
                        and self._speech_follow_suspended):
                    self._poke_speech_follow_idle()
            elif event_type == QEvent.Type.MouseButtonRelease and isinstance(event, QMouseEvent):
                if event.button() == Qt.MouseButton.LeftButton:
                    # Text selection / click: return shortly after release.
                    self._schedule_speech_follow_resume()
                elif event.button() == Qt.MouseButton.MiddleButton:
                    # Middle-button browsing: stay free, snap back after the
                    # wheel/pointer has been idle for the configured delay.
                    self._note_speech_wheel_scroll()
        if (
            watched in (self.transcript.viewport(), self.input.viewport())
            and event.type() == QEvent.Type.MouseButtonRelease
            and isinstance(event, QMouseEvent)
            and event.button() == Qt.MouseButton.RightButton
        ):
            self._show_context_menu(
                self.transcript if watched is self.transcript.viewport()
                else self.input,
                event.globalPosition().toPoint(),
            )
            event.accept()
            return True
        if event.type() == QEvent.Type.Wheel and isinstance(event, QWheelEvent):
            if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                delta = event.angleDelta().y()
                if delta:
                    self._set_chat_font_size(
                        self._chat_font_size + (1 if delta > 0 else -1))
                    event.accept()
                    return True
        return super().eventFilter(watched, event)

    def _create_context_menu(self) -> QMenu:
        menu = QMenu(self)
        menu.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self._copy_context_action = menu.addAction("Copy")
        self._copy_context_action.triggered.connect(
            self._copy_context_text)
        self._cut_context_action = menu.addAction("Cut")
        self._cut_context_action.triggered.connect(
            self._cut_context_text)
        self._paste_context_action = menu.addAction("Paste")
        self._paste_context_action.triggered.connect(
            self._paste_context_text)
        self._select_all_context_action = menu.addAction("Select All")
        self._select_all_context_action.triggered.connect(
            self._select_all_context_text)
        menu.addSeparator()
        refresh_action = menu.addAction("Refresh")
        refresh_action.triggered.connect(self.transcript.refreshRequested.emit)
        reopen_action = menu.addAction("ReOpen")
        reopen_action.triggered.connect(self.transcript.reopenRequested.emit)
        return style_context_menu(menu)

    def _show_context_menu(
        self,
        target: QTextEdit | QPlainTextEdit,
        global_position,
    ) -> None:
        self._context_menu_target = target
        has_text = bool(target.toPlainText().strip())
        self._copy_context_action.setEnabled(has_text)
        has_selection = target.textCursor().hasSelection()
        is_editable = target is self.input and not target.isReadOnly()
        self._cut_context_action.setEnabled(
            is_editable and has_selection)
        self._paste_context_action.setEnabled(
            is_editable
            and bool(QApplication.clipboard().text()))
        self._select_all_context_action.setEnabled(has_text)
        self._context_menu.popup(global_position)

    def _copy_context_text(self) -> None:
        target = self._context_menu_target
        if target is None:
            return
        cursor = target.textCursor()
        text = cursor.selectedText() if cursor.hasSelection() else target.toPlainText()
        QApplication.clipboard().setText(
            text.replace("\u2029", "\n").replace("\u2028", "\n"))

    def _select_all_context_text(self) -> None:
        if self._context_menu_target is not None:
            self._context_menu_target.selectAll()

    def _cut_context_text(self) -> None:
        target = self._context_menu_target
        if (
            target is self.input
            and target is not None
            and not target.isReadOnly()
            and target.textCursor().hasSelection()
        ):
            target.cut()

    def _paste_context_text(self) -> None:
        target = self._context_menu_target
        if (
            target is self.input
            and target is not None
            and not target.isReadOnly()
            and bool(QApplication.clipboard().text())
        ):
            target.paste()

    def _set_chat_font_size(self, size: float) -> None:
        self._chat_font_size = min(30.0, max(8.0, size))
        self._settings_provider()["chat_font_size"] = self._chat_font_size
        self._apply_chat_font_size()
        self._font_size_save_timer.start()

    def _save_chat_font_size(self) -> None:
        from config.settings import load, save

        try:
            persisted = load()
            persisted["chat_font_size"] = self._chat_font_size
            save(persisted)
        except (OSError, TypeError, ValueError):
            log.exception("Could not save chat font size")

    def _build_speed_menu(self) -> None:
        panel = QWidget(self.speed_menu)
        panel.setObjectName("chatReadingSpeedPanel")
        panel.setFixedWidth(240)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(6)

        self._speed_display = QLabel(panel)
        self._speed_display.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self._speed_display)

        self._speed_slider = QSlider(Qt.Orientation.Horizontal, panel)
        self._speed_slider.setRange(25, 200)
        self._speed_slider.setSingleStep(1)
        self._speed_slider.setPageStep(25)
        self._speed_slider.setAccessibleName("Reading speed slider")
        self._speed_slider.setValue(round(self._speech_rate * 100))
        self._speed_slider.valueChanged.connect(self._set_speech_rate)
        layout.addWidget(self._speed_slider)

        action = QWidgetAction(self.speed_menu)
        action.setDefaultWidget(panel)
        self.speed_menu.addAction(action)
        self._update_speed_controls(self._speech_rate)

    def _show_speed_menu(self) -> None:
        self.speed_menu.adjustSize()
        self.speed_menu.popup(
            self.speed_button.mapToGlobal(
                self.speed_button.rect().bottomLeft()))

    def _update_speed_controls(self, speed: float) -> None:
        language_name = (
            "Arabic"
            if self._speech_rate_setting_key(self._settings_provider())
            == "speech_rate_arabic"
            else "Other languages"
        )
        self._speed_display.setText(
            f"{language_name} reading speed: {speed:.2f}x")
        self.speed_button.setText(f"{speed:.1f}x")
        self.speed_button.setToolTip(
            f"{language_name} reading speed: {speed:.2f}x")

    @staticmethod
    def _speech_rate_setting_key(settings: dict) -> str:
        return speech_rate_setting_key(settings, chat=True)

    @classmethod
    def _configured_speech_rate(cls, settings: dict) -> float:
        return configured_speech_rate(settings, chat=True)

    def refresh_speech_settings(self) -> None:
        """Apply the shared Arabic/other-language speed settings."""
        settings = self._settings_provider()
        self._speech_rate = self._configured_speech_rate(settings)
        if hasattr(self, "_player"):
            self._player.setPlaybackRate(self._speech_rate)
        if hasattr(self, "_speed_slider"):
            self._speed_slider.blockSignals(True)
            self._speed_slider.setValue(round(self._speech_rate * 100))
            self._speed_slider.blockSignals(False)
            self._update_speed_controls(self._speech_rate)

    def _set_speech_rate(self, value: int) -> None:
        self._speech_rate = normalize_speed(value / 100)
        self._player.setPlaybackRate(self._speech_rate)
        self._update_speed_controls(self._speech_rate)
        self._fit_chat_action_buttons()
        settings = self._settings_provider()
        setting_key = self._speech_rate_setting_key(settings)
        pending = getattr(self, "_pending_speech_rate_save", None)
        if pending is not None and pending[0] != setting_key:
            self._save_speech_rate()
        settings[setting_key] = self._speech_rate
        settings["chat_speech_rate"] = self._speech_rate
        self._pending_speech_rate_save = (setting_key, self._speech_rate)
        self._speech_rate_save_timer.start()

    def _save_speech_rate(self) -> None:
        from config.settings import load, save

        try:
            persisted = load()
            setting_key, speed = getattr(self, "_pending_speech_rate_save", None) or (
                self._speech_rate_setting_key(self._settings_provider()), self._speech_rate)
            persisted[setting_key] = speed
            persisted["chat_speech_rate"] = speed
            save(persisted)
            self._pending_speech_rate_save = None
        except (OSError, TypeError, ValueError):
            log.exception("Could not save Chat reading speed")

    def _apply_chat_font_size(self) -> None:
        font = self.transcript.font()
        font.setPointSizeF(self._chat_font_size)
        self.transcript.setFont(font)
        self.transcript.document().setDefaultFont(font)
        self.input.setFont(font)

    @staticmethod
    def _line_spacing(settings: dict) -> int:
        try:
            spacing = int(settings.get("line_spacing_px", DEFAULT_LINE_SPACING))
        except (TypeError, ValueError):
            return DEFAULT_LINE_SPACING
        return max(MIN_LINE_SPACING, min(MAX_LINE_SPACING, spacing))

    @staticmethod
    def _translation_side_margin(settings: dict) -> int:
        try:
            margin = int(settings.get(
                "translation_side_margin_px",
                DEFAULT_TRANSLATION_SIDE_MARGIN_PX))
        except (TypeError, ValueError):
            margin = DEFAULT_TRANSLATION_SIDE_MARGIN_PX
        return max(
            MIN_TRANSLATION_SIDE_MARGIN_PX,
            min(MAX_TRANSLATION_SIDE_MARGIN_PX, margin))

    @staticmethod
    def _translation_top_bottom_margin(settings: dict) -> int:
        try:
            margin = int(settings.get(
                "translation_top_bottom_margin_px",
                DEFAULT_TRANSLATION_TOP_BOTTOM_MARGIN_PX))
        except (TypeError, ValueError):
            margin = DEFAULT_TRANSLATION_TOP_BOTTOM_MARGIN_PX
        return max(
            MIN_TRANSLATION_TOP_BOTTOM_MARGIN_PX,
            min(MAX_TRANSLATION_TOP_BOTTOM_MARGIN_PX, margin))

    def _apply_line_spacing(self, settings: dict | None = None) -> None:
        """Apply Settings line spacing and margins to the transcript.

        Mirrors the popup: block line height from ``line_spacing_px`` plus
        paragraph gaps, and root-frame margins from the side/top-bottom
        margin settings (the transcript stylesheet padding is 0, so these
        frame margins are the visible insets).
        """
        if settings is None:
            settings = self._settings_provider()
        spacing = self._line_spacing(settings)
        side_margin = self._translation_side_margin(settings)
        vertical_margin = self._translation_top_bottom_margin(settings)
        document = self.transcript.document()
        root_format = document.rootFrame().frameFormat()
        root_format.setTopMargin(vertical_margin)
        root_format.setBottomMargin(vertical_margin)
        root_format.setLeftMargin(side_margin)
        root_format.setRightMargin(side_margin)
        document.rootFrame().setFrameFormat(root_format)
        paragraph_gap = max(
            1.0,
            QFontMetricsF(self.transcript.font()).lineSpacing() + spacing,
        )
        previous_block_is_code = False
        block = document.begin()
        while block.isValid():
            block_format = block.blockFormat()
            next_block = block.next()
            is_code = block_format.hasProperty(
                QTextFormat.Property.BlockCodeFence)
            next_is_code = (
                next_block.isValid()
                and next_block.blockFormat().hasProperty(
                    QTextFormat.Property.BlockCodeFence)
            )
            current_list = block.textList()
            next_list = next_block.textList() if next_block.isValid() else None
            block_format.setTopMargin(
                paragraph_gap if is_code and not previous_block_is_code else 0)
            if is_code:
                bottom_margin = paragraph_gap if not next_is_code else 0
            else:
                bottom_margin = (
                    paragraph_gap
                    if next_block.isValid()
                    and not next_is_code
                    and not (current_list is not None and next_list is not None)
                    else 0
                )
            block_format.setBottomMargin(bottom_margin)
            if spacing == 0 or is_code:
                block_format.clearProperty(QTextFormat.Property.LineHeight)
                block_format.clearProperty(QTextFormat.Property.LineHeightType)
            else:
                block_format.setLineHeight(
                    float(spacing),
                    int(QTextBlockFormat.LineHeightTypes.LineDistanceHeight.value),
                )
            cursor = QTextCursor(block)
            cursor.setBlockFormat(block_format)
            previous_block_is_code = is_code
            block = next_block

    @staticmethod
    def _safe_font_family(base_font, family: str) -> str | None:
        if not isinstance(family, str) or not family:
            return None
        from PySide6.QtGui import QFont
        selected_font = QFont(base_font)
        selected_font.setFamily(family)
        natural_spacing = QFontMetricsF(base_font).lineSpacing()
        selected_spacing = QFontMetricsF(selected_font).lineSpacing()
        if natural_spacing > 0 and selected_spacing > natural_spacing * 2:
            log.warning(
                "Using the application font instead of translation font %r "
                "because its line spacing is unusually large (%.1f px vs "
                "%.1f px).",
                family, selected_spacing, natural_spacing,
            )
            return None
        return family

    def _clear_script_font_families(self, document) -> None:
        """Drop per-script font families, reverting runs to the base font."""
        block = document.begin()
        while block.isValid():
            local_qt = 0
            iterator = block.begin()
            while not iterator.atEnd():
                fragment = iterator.fragment()
                fragment_text = fragment.text()
                width = len(fragment_text.encode("utf-16-le")) // 2
                char_format = fragment.charFormat()
                if char_format.hasProperty(QTextFormat.Property.FontFamilies):
                    cleared = QTextCharFormat(char_format)
                    cleared.clearProperty(QTextFormat.Property.FontFamilies)
                    cursor = QTextCursor(document)
                    cursor.setPosition(block.position() + local_qt)
                    cursor.setPosition(
                        block.position() + local_qt + width,
                        QTextCursor.MoveMode.KeepAnchor)
                    cursor.setCharFormat(cleared)
                local_qt += width
                iterator += 1
            block = block.next()

    def _apply_script_font_families(
        self, document, settings: dict | None = None, *,
        clear_missing: bool = False,
    ) -> None:
        """Paint Arabic runs in the Arabic font and Latin runs in the Latin
        font from Settings, mirroring the translation popup."""
        if settings is None:
            settings = self._settings_provider()
        arabic_font = settings.get("translation_font_arabic", "")
        latin_font = settings.get("translation_font_latin", "")
        legacy_font = settings.get("translation_font", "")
        if not arabic_font and not latin_font and legacy_font:
            arabic_font = latin_font = legacy_font
        base_font = document.defaultFont()
        arabic_font = self._safe_font_family(base_font, arabic_font)
        latin_font = self._safe_font_family(base_font, latin_font)
        if not arabic_font and not latin_font:
            if clear_missing:
                self._clear_script_font_families(document)
            return
        families = {"arabic": arabic_font, "latin": latin_font}
        block = document.begin()
        while block.isValid():
            text = block.text()
            run_kind = None
            qt_position = block.position()
            run_qt_start = qt_position
            for character in text:
                codepoint = ord(character)
                if (
                    0x0600 <= codepoint <= 0x06FF
                    or 0x0750 <= codepoint <= 0x077F
                    or 0x0870 <= codepoint <= 0x089F
                    or 0x08A0 <= codepoint <= 0x08FF
                    or 0xFB50 <= codepoint <= 0xFDFF
                    or 0xFE70 <= codepoint <= 0xFEFF
                    or 0x1EE00 <= codepoint <= 0x1EEFF
                ):
                    kind = "arabic"
                elif (
                    character.isalpha()
                    and unicodedata.name(character, "").startswith("LATIN ")
                ):
                    kind = "latin"
                else:
                    kind = None
                width = 2 if codepoint > 0xFFFF else 1
                if kind != run_kind:
                    family = families.get(run_kind)
                    if family and run_qt_start < qt_position:
                        cursor = QTextCursor(document)
                        cursor.setPosition(run_qt_start)
                        cursor.setPosition(
                            qt_position, QTextCursor.MoveMode.KeepAnchor)
                        char_format = QTextCharFormat()
                        char_format.setFontFamilies([family])
                        cursor.mergeCharFormat(char_format)
                    run_kind = kind
                    run_qt_start = qt_position
                qt_position += width
            family = families.get(run_kind)
            if family and run_qt_start < qt_position:
                cursor = QTextCursor(document)
                cursor.setPosition(run_qt_start)
                cursor.setPosition(
                    qt_position, QTextCursor.MoveMode.KeepAnchor)
                char_format = QTextCharFormat()
                char_format.setFontFamilies([family])
                cursor.mergeCharFormat(char_format)
            block = block.next()

    def refresh_font_settings(self, settings: dict | None = None) -> bool:
        """Adopt Font Size / Arabic / Latin font changes from Settings.

        A chat-local Ctrl+wheel zoom (``chat_font_size``) is preserved:
        only a change to the shared ``font_size`` setting since it was
        last seen is adopted as the new chat size.
        """
        if settings is None:
            settings = self._settings_provider()
        changed = False
        try:
            font_size = float(settings.get("font_size", 17) or 17)
        except (TypeError, ValueError):
            font_size = self._font_size_seen
        if font_size != self._font_size_seen:
            self._font_size_seen = font_size
            adopted = min(30.0, max(8.0, font_size))
            if adopted != self._chat_font_size:
                self._chat_font_size = adopted
                changed = True
        families = (
            str(settings.get("translation_font_arabic", "") or ""),
            str(settings.get("translation_font_latin", "") or ""),
            str(settings.get("translation_font", "") or ""),
        )
        families_changed = families != self._font_families_seen
        if families_changed:
            self._font_families_seen = families
        typography = (
            self._line_spacing(settings),
            self._translation_side_margin(settings),
            self._translation_top_bottom_margin(settings),
        )
        typography_changed = typography != self._typography_seen
        if typography_changed:
            self._typography_seen = typography
        if changed:
            self._apply_chat_font_size()
            if self._theme_colors:
                self.apply_theme(dict(self._theme_colors))
        if typography_changed:
            self._apply_line_spacing(settings)
        if families_changed:
            # Paints in place, preserving scroll (unlike a full re-render).
            # The passed settings win over the provider so the Settings
            # dialog's live preview (not yet saved) takes effect at once.
            self._apply_script_font_families(
                self.transcript.document(), settings, clear_missing=True)
        return changed or families_changed or typography_changed

    def send_message(self) -> None:
        question = self.input.toPlainText().strip()
        if not question:
            return
        self._send_question(question)

    def explain_selection(self, style: str = "context") -> None:
        selected_text = (
            self._explanation_selection or self._translation_context
        ).strip()
        if not selected_text:
            return
        instruction = explanation_instruction(style)
        self._send_question(
            f"{instruction}\n\nSelected text:\n{selected_text}",
            clear_input=False,
            display_question=f"Explain: {selected_text}",
        )

    def _send_question(
        self,
        question: str,
        *,
        clear_input: bool = True,
        display_question: str | None = None,
    ) -> None:
        if (
            self._shutting_down or not question
            or self._worker is not None
            or self._streaming_active
        ):
            return
        self._stop_speech()
        self._messages.append({"role": "user", "content": question})
        self._entries.append((
            "user",
            question if display_question is None else display_question,
        ))
        if clear_input:
            self.input.clear()
        self.send_button.setEnabled(False)
        self.send_button.setText("…")
        self.explain_button.setEnabled(False)
        self._streaming_response = ""
        self._rendered_streaming_response = ""
        self._streaming_active = True
        self._streaming_final_answer = None
        settings = dict(self._settings_provider())
        self._request_started_at = time.perf_counter()
        worker = ChatWorker(
            self._messages, settings, "", self._translation_context)
        worker.setParent(self)
        self._worker = worker
        worker.done.connect(self._on_reply)
        worker.partial.connect(self._on_partial_reply)
        worker.failed.connect(self._on_error)
        worker.finished.connect(self._on_finished)
        worker.start()
        self._render()

    def _on_reply(self, answer: str) -> None:
        if self.sender() is not self._worker:
            return
        if self._request_started_at is not None:
            elapsed = time.perf_counter() - self._request_started_at
            self._request_started_at = None
            if self._duration_callback is not None:
                try:
                    self._duration_callback(elapsed)
                except Exception:
                    pass
        self._stop_speech()
        self._streaming_response = answer
        self._streaming_final_answer = answer
        if not self._streaming_timer.isActive():
            self._streaming_timer.start()

    def _on_error(self, error: str) -> None:
        if self.sender() is not self._worker:
            return
        self._streaming_timer.stop()
        partial_answer = self._streaming_response.strip()
        if partial_answer:
            self._entries.append(("incomplete", partial_answer))
        self._streaming_response = ""
        self._rendered_streaming_response = ""
        self._streaming_active = False
        self._streaming_final_answer = None
        if self._messages and self._messages[-1]["role"] == "user":
            self._messages.pop()
        self._entries.append(("error", error))
        self._render()

    def _on_finished(self) -> None:
        worker = self.sender()
        if worker is self._worker:
            self._worker = None
        self.send_button.setText("Send")
        self.send_button.setEnabled(not self._streaming_active)
        self._update_explain_button_state()
        if isinstance(worker, ChatWorker):
            worker.deleteLater()

    def clear_chat(self) -> None:
        if self._worker is not None or self._streaming_active:
            return
        self._stop_speech()
        self._cancel_routed_speech_prefetch()
        self._messages.clear()
        self._entries.clear()
        self.transcript.clear()
        self.input.clear()
        self._streaming_response = ""
        self._rendered_streaming_response = ""
        self._streaming_final_answer = None
        self._translation_entry_index = None
        self._routed_entry_indexes.clear()
        self._routed_message_indexes.clear()
        self._routed_speech_text = ""
        self._routed_speech_document_start = None
        self._routed_excluded_ranges = []

    def _math_text_color(self) -> QColor:
        themed = (self._theme_colors or {}).get("text")
        if themed:
            return QColor(str(themed))
        return self.transcript.palette().text().color()

    def _insert_math_images(self, segments) -> None:
        """Replace math placeholder tokens with typeset formula images.

        Mirrors ``TranslatePopup._insert_math_images`` (same renderer and
        alt-text property) but painted in the chat theme's text color.
        """
        document = self.transcript.document()
        widget_font = self.transcript.font()
        font_px = widget_font.pixelSize()
        if font_px <= 0:
            font_px = widget_font.pointSizeF() * 96.0 / 72.0
        metrics = QFontMetricsF(widget_font)
        center_offset = (metrics.ascent() - metrics.descent()) / 2.0
        color = self._math_text_color()
        for index, segment in enumerate(segments):
            image, width, height = render_math_image(
                segment.latex,
                display=segment.display,
                font_px=font_px,
                color=color,
                center_offset=None if segment.display else center_offset,
            )
            name = f"capio-chat-math-{index}"
            document.addResource(
                QTextDocument.ResourceType.ImageResource, QUrl(name), image)
            cursor = document.find(segment.placeholder)
            if cursor.isNull():
                continue
            image_format = QTextImageFormat()
            image_format.setName(name)
            image_format.setWidth(width)
            image_format.setHeight(height)
            image_format.setProperty(
                QTextFormat.Property.UserProperty, segment.alt)
            if not segment.display:
                image_format.setVerticalAlignment(
                    QTextCharFormat.VerticalAlignment.AlignMiddle)
            cursor.removeSelectedText()
            cursor.insertImage(image_format)
            if segment.display:
                block = cursor.block()
                block_format = block.blockFormat()
                block_format.setAlignment(Qt.AlignmentFlag.AlignCenter)
                block_format.setLayoutDirection(
                    Qt.LayoutDirection.LeftToRight)
                block_cursor = QTextCursor(block)
                block_cursor.setBlockFormat(block_format)

    def _apply_code_block_style(self) -> None:
        """Style fenced code blocks like the popup does.

        The transcript's plain setMarkdown leaves code as ordinary prose;
        the popup's grey, fixed-pitch blocks are how the reader is meant
        to see examples (LilyPond/LaTeX) in detail. Mirror that here with
        theme-aware colors, without touching the text itself.
        """
        document = self.transcript.document()
        colors = self._theme_colors or {}
        # Barely-there strip: a fixed blue tint at 10% over the surface,
        # independent of the theme accent, the selection color and the
        # yellow speech highlight (each color stays its own).
        surface = QColor(colors.get("surface", "#21262D"))
        tint = QColor("#4A90D9")
        blend = 0.10
        code_background = QColor(
            round(surface.red() + (tint.red() - surface.red()) * blend),
            round(surface.green() + (tint.green() - surface.green()) * blend),
            round(surface.blue() + (tint.blue() - surface.blue()) * blend),
        )
        code_foreground = QColor(colors.get("text", "#F0F6FC"))
        base_size = self.transcript.font().pointSizeF()
        if base_size <= 0:
            base_size = 12.0
        code_size = max(9.0, base_size * 0.85)
        code_gap = max(1.0, QFontMetricsF(document.defaultFont()).lineSpacing())
        previous_is_code = False
        block = document.begin()
        while block.isValid():
            block_format = block.blockFormat()
            is_code = block_format.hasProperty(
                QTextFormat.Property.BlockCodeFence)
            next_block = block.next()
            next_is_code = (
                next_block.isValid()
                and next_block.blockFormat().hasProperty(
                    QTextFormat.Property.BlockCodeFence)
            )
            if is_code:
                block_format.setBackground(code_background)
                block_format.setLeftMargin(10)
                block_format.setRightMargin(10)
                block_format.setNonBreakableLines(False)
                block_format.setTopMargin(
                    code_gap if not previous_is_code else 0)
                block_format.setBottomMargin(
                    code_gap if not next_is_code else 0)
                cursor = QTextCursor(block)
                cursor.setBlockFormat(block_format)
                cursor.select(QTextCursor.SelectionType.BlockUnderCursor)
                char_format = QTextCharFormat()
                char_format.setFontPointSize(code_size)
                char_format.setFontFixedPitch(True)
                char_format.setForeground(code_foreground)
                cursor.mergeCharFormat(char_format)
            previous_is_code = is_code
            block = next_block

    def _render(self) -> None:
        # Every render rebuilds the document, so a resume position captured
        # before it would point into unrelated text.
        self._speech_resume_position = None
        self._speech_resume_message_start = None
        settings = self._settings_provider()
        target_language = str(settings.get("target_language", "ar"))
        response_language = str(
            settings.get("chat_reply_language", target_language)
            if settings.get("chat_reply_language_only", False)
            else target_language
        )
        transcript_direction = (
            Qt.LayoutDirection.RightToLeft
            if response_language in {"ar", "fa", "he", "ur"}
            else Qt.LayoutDirection.LeftToRight
        )
        input_direction = (
            Qt.LayoutDirection.RightToLeft
            if target_language in {"ar", "fa", "he", "ur"}
            else Qt.LayoutDirection.LeftToRight
        )
        self.transcript.setLayoutDirection(transcript_direction)
        option = self.transcript.document().defaultTextOption()
        option.setTextDirection(transcript_direction)
        option.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.transcript.document().setDefaultTextOption(option)
        self.input.setLayoutDirection(input_direction)
        input_option = self.input.document().defaultTextOption()
        input_option.setTextDirection(input_direction)
        input_option.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.input.document().setDefaultTextOption(input_option)

        blocks = []
        math_segments = []
        entries = list(self._entries)
        if self._streaming_active:
            entries.append(("assistant", self._streaming_response))
        for role, text in entries:
            if role == "user":
                content = "\n".join(
                    "> " + re.sub(r"([\\`*_{}\[\]()#+.!|~-])", r"\\\1", line)
                    for line in text.splitlines() or [""]
                )
                blocks.append(f"**You**\n\n{content}")
            elif role == "assistant":
                prepared, segments = prepare_math_markdown(text)
                math_segments.extend(segments)
                blocks.append(f"**Chat**\n\n{prepared}")
            elif role == "translation-streaming":
                # First pass of a routed translation: the raw streamed
                # markdown, escaped so every marker stays visible until
                # the finished translation replaces it with the render.
                escaped = "\n".join(
                    re.sub(r"([\\`*_{}\[\]()#+.!|~<>-])", r"\\\1", line)
                    for line in text.splitlines() or [""]
                )
                blocks.append(escaped)
            elif role in ("translation", "translation-pending"):
                # No heading or model badge: the routed translation is shown
                # bare, set off from neighbouring entries only by the
                # separator. Speech/message segmentation splits on those
                # separators (see _document_segments).
                if role == "translation-pending":
                    blocks.append(f"_{text}_")
                else:
                    prepared, segments = prepare_math_markdown(text)
                    math_segments.extend(segments)
                    blocks.append(prepared)
            elif role == "incomplete":
                prepared, segments = prepare_math_markdown(text)
                math_segments.extend(segments)
                blocks.append(f"**Chat (incomplete)**\n\n{prepared}")
            else:
                blocks.append(f"**Error**\n\n{text}")
        self.transcript.setMarkdown("\n\n---\n\n".join(blocks))
        self._apply_code_block_style()
        self._apply_line_spacing()
        self._apply_script_font_families(self.transcript.document())
        if math_segments:
            self._insert_math_images(math_segments)
        self._rendered_streaming_response = (
            self._streaming_response if self._worker is not None else "")
        self.transcript.verticalScrollBar().setValue(
            self.transcript.verticalScrollBar().maximum())
        self._sync_speech_controls()

    def _on_partial_reply(self, text: str) -> None:
        if self.sender() is not self._worker:
            return
        previous = self._streaming_response
        if not text.startswith(previous):
            self._streaming_response = text
            self._rendered_streaming_response = ""
            self._render()
        else:
            self._streaming_response = text
        if not self._streaming_timer.isActive():
            self._streaming_timer.start()

    def _render_next_stream_piece(self) -> None:
        remaining = self._streaming_response[
            len(self._rendered_streaming_response):]
        if not remaining:
            if self._streaming_final_answer is not None:
                self._finish_streamed_reply()
            else:
                self._streaming_timer.stop()
            return

        match = re.match(r"\s*\S+\s*", remaining)
        if match is None:
            self._streaming_timer.stop()
            return
        piece = match.group()
        is_final = self._streaming_final_answer is not None
        if not piece[-1:].isspace() and not is_final:
            self._streaming_timer.stop()
            return

        cursor = QTextCursor(self.transcript.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.insertText(piece)
        self.transcript.setTextCursor(cursor)
        self.transcript.ensureCursorVisible()
        self._rendered_streaming_response += piece

        if self._rendered_streaming_response == self._streaming_response:
            if is_final:
                self._finish_streamed_reply()
            else:
                self._streaming_timer.stop()

    def _finish_streamed_reply(self) -> None:
        answer = self._streaming_final_answer
        if answer is None:
            return
        self._streaming_timer.stop()
        self._streaming_active = False
        self._streaming_final_answer = None
        self._streaming_response = ""
        self._rendered_streaming_response = ""
        self._messages.append({"role": "assistant", "content": answer})
        self._entries.append(("assistant", answer))
        self._render()
        self.send_button.setText("Send")
        self.send_button.setEnabled(self._worker is None)
        self._update_explain_button_state()

    def _on_transcript_position_clicked(self, position: int) -> None:
        # A word click always starts the read from that word, even while
        # something is already playing.
        self._start_speech_from_position(position)

    def _toggle_message_speech(self, position: int) -> None:
        """Pause or resume the read when the empty space of a message is clicked.

        Clicking words is not a toggle: a word click always starts the read
        from that word. Only a click on the blank space around the words pauses
        the voice, and a later blank click resumes it from the last spoken
        word. A blank click while nothing is playing starts the whole message.
        """
        message = self._transcript_message_at_position(position)
        if message is None:
            return
        role, marker_position, content_blocks = (
            message[0], message[1], message[3])
        if role not in {"user", "assistant"}:
            return
        if not any(block.text().strip() for block in content_blocks):
            return
        if (
            self._speech_active
            and self._speech_message_start == marker_position
        ):
            if self._speech_paused:
                self._resume_speech()
            else:
                self._pause_speech()
            return
        self._start_speech_from_position(position, whole_message=True)

    def _transcript_message_at_position(self, position: int):
        document = self.transcript.document()
        cursor = QTextCursor(document)
        cursor.setPosition(max(0, min(position, document.characterCount() - 1)))
        blocks = self._transcript_blocks(document)
        clicked_number = cursor.block().blockNumber()
        segments = self._document_segments(blocks)
        # The segment containing the clicked block (its heading counts as
        # inside); a click on a separator belongs to the previous segment.
        chosen = None
        for segment in segments:
            numbers = [b.blockNumber() for b in segment["blocks"]]
            if segment["heading"] is not None:
                numbers.append(segment["heading"].blockNumber())
            if clicked_number in numbers:
                chosen = segment
                break
            if segment["blocks"] and segment["blocks"][-1].blockNumber() < clicked_number:
                chosen = segment
        if chosen is None:
            return None
        heading = chosen["heading"]
        marker_position = (
            heading.position() if heading is not None
            else chosen["blocks"][0].position())
        return chosen["role"], marker_position, cursor, chosen["blocks"]

    def _on_transcript_background_clicked(self, position: int) -> None:
        self._toggle_message_speech(position)

    _CODE_STRONG_RE = re.compile(
        r"(^|[\s\\])(clef\s+\w+|key\s+[\w#]+\s+(major|minor)|timeSignatureFraction"
        r"|set\s+Staff\.|newstaffsystem|newmsig|setclef|meterfrac|begin"
        r"|<<|>>|\\(relative|clef|key|time|set|new|context|meter|notes|enotes)\b)")
    _CODE_TOKEN_RE = re.compile(
        r"^([a-g](?:isis|eses|is|es|s)?[,']*\d*|[<>()\[\]{}|\\/+.:=-]+"
        r"|\d+/\d+|clef|bass|treble|major|minor|key|set|Staff\.[\w.]+"
        r"|\\?(?:newstaffsystem|newmsig|setclef|meterfrac|meter|notes|enotes"
        r"|znotes|ibbl|clef|key|begin|end|carry|bar)[\w{}()]*)$")

    @classmethod
    def _looks_like_code_block(cls, text: str) -> bool:
        """Heuristic for unfenced LilyPond/LaTeX listings in prose flow.

        Requires a strong code marker (``clef ...``, ``Staff.``, ``<<``…)
        plus a majority of code-like tokens, so ordinary sentences that
        merely mention those words are still read aloud.
        """
        tokens = text.split()
        if len(tokens) < 3 or not cls._CODE_STRONG_RE.search(text):
            return False
        codeish = sum(1 for token in tokens if cls._CODE_TOKEN_RE.match(token))
        return codeish / len(tokens) >= 0.5

    @classmethod
    def _speech_block_info(cls, block):
        """Return (spoken text, excluded local ranges) for one block.

        Code fences (LilyPond/LaTeX listings in translations) and
        fixed-pitch runs become spaces of the same length, so TTS skips
        them while document offsets stay aligned for highlighting. The
        excluded local ranges let the highlight split around them instead
        of ever painting a code/example block.
        """
        text = block.text()
        if block.blockFormat().hasProperty(
                QTextFormat.Property.BlockCodeFence):
            if text:
                return " " * len(text), [(0, len(text))]
            return "", []
        parts = []
        excluded: list[tuple[int, int]] = []
        offset = 0
        iterator = block.begin()
        while not iterator.atEnd():
            fragment = iterator.fragment()
            fragment_text = fragment.text()
            if fragment_text == "\ufffc" or fragment.charFormat().isImageFormat():
                # Typeset math image: one document character, kept as a
                # same-length space so speech offsets stay aligned.
                parts.append(" " * len(fragment_text))
            elif fragment.charFormat().fontFixedPitch():
                if fragment_text:
                    excluded.append((offset, offset + len(fragment_text)))
                parts.append(" " * len(fragment_text))
            else:
                parts.append(fragment_text)
            offset += len(fragment_text)
            iterator += 1
        joined = "".join(parts)
        if cls._looks_like_code_block(joined):
            if joined:
                return " " * len(joined), [(0, len(joined))]
            return "", []
        return joined, excluded

    @classmethod
    def _speech_block_text(cls, block) -> str:
        return cls._speech_block_info(block)[0]

    @staticmethod
    def _speech_excluded_offsets(
        speech_texts: list[str],
        excluded_locals: list[list[tuple[int, int]]],
        first_index: int,
        last_index: int,
        trim: int,
        final_length: int,
    ) -> list[tuple[int, int]]:
        """Map block-local blanked ranges into the sliced speech text."""
        ranges: list[tuple[int, int]] = []
        cursor = 0
        for index in range(first_index, last_index + 1):
            text = speech_texts[index]
            for local_start, local_end in excluded_locals[index]:
                start = max(0, cursor + local_start - trim)
                end = min(final_length, cursor + local_end - trim)
                if end > start:
                    ranges.append((start, end))
            cursor += len(text) + 1
        return ranges

    def _start_speech_from_position(
        self, position: int, *, whole_message: bool = False,
        resume: bool = False,
    ) -> None:
        if not resume:
            self._speech_stream_recovery_attempts = 0
        settings = dict(self._settings_provider())
        self.refresh_speech_settings()
        engine = str(settings.get("speech_engine", "edge"))
        api_key = str(settings.get("gemini_key") or "")
        if not speech_available(engine, api_key):
            self.context_notice.setText(speech_missing_message(engine))
            self.context_notice.show()
            return
        self._update_context_notice()

        message = self._transcript_message_at_position(position)
        if message is None:
            return
        role, marker_position, cursor, content_blocks = message
        if role not in {"user", "assistant"}:
            return
        clicked_block = cursor.block()
        content_index = next(
            (
                index for index, block in enumerate(content_blocks)
                if block.position() == clicked_block.position()
            ),
            None,
        )
        clicked_in_content = content_index is not None
        clicked_speech_text = (
            self._speech_block_text(clicked_block)
            if clicked_in_content else ""
        )
        if clicked_in_content and not clicked_speech_text.strip():
            # Clicked inside a code block: nothing speakable there, so
            # read the message from its first speakable block instead of
            # doing nothing.
            whole_message = True

        # Keep every block between the start and the last speakable block
        # in the speech text, blanking code blocks with spaces of the same
        # length. Speech offsets then stay 1:1 with transcript document
        # offsets, so the highlight jumps over examples exactly as the
        # voice does instead of drifting onto them.
        speech_infos = [
            self._speech_block_info(block) for block in content_blocks
        ]
        speech_texts = [text for text, _excluded in speech_infos]
        excluded_locals = [excluded for _text, excluded in speech_infos]
        readable_indexes = [
            index for index, text in enumerate(speech_texts) if text.strip()
        ]
        if not readable_indexes:
            return

        # A click on the "You"/"Chat" header or on the blank line around it is
        # still inside the message area: read the whole message from its first
        # sentence. Only a click on a word starts from that word.
        if whole_message or not clicked_in_content:
            first_index = readable_indexes[0]
            last_index = readable_indexes[-1]
            first_block = content_blocks[first_index]
            first_text = speech_texts[first_index]
            joined_text = "\n".join(
                speech_texts[first_index:last_index + 1])
            leading_whitespace = (
                len(joined_text) - len(joined_text.lstrip()))
            speech_text = joined_text[leading_whitespace:].rstrip()
            excluded_ranges = self._speech_excluded_offsets(
                speech_texts, excluded_locals, first_index, last_index,
                leading_whitespace, len(speech_text))
            document_start = (
                first_block.position()
                + python_to_qt_position(first_text, leading_whitespace)
            )
            start = speech_start_offset(speech_text, 0)
        else:
            clicked_text = clicked_speech_text
            text_position = qt_to_python_position(
                clicked_text, cursor.positionInBlock())
            start_offset = speech_start_offset(clicked_text, text_position)
            if start_offset >= len(clicked_text):
                return
            last_index = max(readable_indexes[-1], content_index)
            joined_text = "\n".join(
                speech_texts[content_index:last_index + 1])
            speech_text = joined_text[start_offset:].rstrip()
            if not speech_text.strip():
                return
            excluded_ranges = self._speech_excluded_offsets(
                speech_texts, excluded_locals, content_index, last_index,
                start_offset, len(speech_text))
            document_start = (
                clicked_block.position()
                + python_to_qt_position(clicked_text, start_offset)
            )
            start = 0
        if not speech_text.strip():
            return

        # Whole-message coordinates for the joined disk cache. A word click
        # still synthesizes/seeks the suffix in the live path, but the cache
        # lookup uses the full message so a prior Read-aloud or prefetch makes
        # every later word click instant, without a new synthesis request.
        cache_first = readable_indexes[0]
        cache_last = readable_indexes[-1]
        cache_first_block = content_blocks[cache_first]
        cache_first_text = speech_texts[cache_first]
        cache_joined = "\n".join(
            speech_texts[cache_first:cache_last + 1])
        cache_leading = len(cache_joined) - len(cache_joined.lstrip())
        cache_text = cache_joined[cache_leading:].rstrip()
        cache_excluded = self._speech_excluded_offsets(
            speech_texts, excluded_locals, cache_first, cache_last,
            cache_leading, len(cache_text))
        cache_document_start = (
            cache_first_block.position()
            + python_to_qt_position(cache_first_text, cache_leading)
        )
        if whole_message or not clicked_in_content:
            cache_click_offset = 0
        else:
            block_prefix = (
                sum(len(speech_texts[k])
                    for k in range(cache_first, content_index))
                + (content_index - cache_first)
            )
            cache_click_offset = max(
                0, block_prefix + start_offset - cache_leading)

        word_start, word_end = speech_word_span(
            speech_text, speech_start_offset(speech_text, 0))
        if (
            whole_message is False
            and self._speech_active
            and self._speech_message_start == marker_position
        ):
            # Clicking a word inside the message that is already being read:
            # jump straight into the measured audio if that word was spoken.
            # The comparison offset must be the clicked word's position in
            # the *active* speech text; `start` here is 0 by construction
            # (the new speech text begins at the clicked word), which used
            # to seek to the first boundary instead of the clicked word.
            active_offset = -1
            if (
                self._speech_document_start is not None
                and document_start >= self._speech_document_start
            ):
                active_offset = qt_to_python_position(
                    self._speech_text,
                    document_start - self._speech_document_start)
            for boundary in self._speech_boundaries.get(
                self._speech_index, []
            ):
                start_tick, _duration, source_start, source_end = boundary
                if source_start <= active_offset < source_end:
                    path = self._speech_paths.get(self._speech_index)
                    if path is not None:
                        if self._speech_started_callback is not None:
                            self._speech_started_callback()
                        self._speech_paused = False
                        self._sync_speech_controls()
                        self._highlight_speech_range(source_start, source_end)
                        if self._speech_playing_stream:
                            self._play_speech_segment(path, start_tick // 10_000)
                        else:
                            self._player.setPosition(start_tick // 10_000)
                            self._player.play()
                        return
        if self._try_play_cached_message(
            role,
            cache_text,
            cache_document_start,
            cache_excluded,
            marker_position,
            cache_click_offset,
        ):
            return
        self._stop_speech()
        if self._speech_started_callback is not None:
            self._speech_started_callback()
        self._speech_text = speech_text
        self._speech_document_start = document_start
        self._speech_excluded_ranges = excluded_ranges
        self._speech_message_start = marker_position
        self._speech_resume_position = None
        self._speech_resume_message_start = None
        self._speech_index = 0
        self._speech_paths.clear()
        self._speech_boundaries.clear()
        self._speech_active = True
        self._speech_paused = False
        self._speech_error = None
        self._speech_stream_recovered = False
        self._speech_stream_failed = False
        self._speech_last_position_ms = 0
        self._highlight_speech_range(word_start, word_end)
        self._sync_speech_controls()
        self._player.setPlaybackRate(self._speech_rate)
        target_language = str(settings.get("target_language", "ar"))
        response_language = str(
            settings.get("chat_reply_language", target_language)
            if settings.get("chat_reply_language_only", False)
            else target_language
        )

        configured_voice = settings.get("speech_voice")
        voice = (
            configured_voice
            if isinstance(configured_voice, str) and configured_voice
            else ARABIC_VOICE
        )
        read_latin_words = bool(
            settings.get("speech_read_latin_words", False))
        if role == "user" and _LATIN_LETTER.search(self._speech_text):
            # The user's own bubble is written in the language they asked in
            # (often English) while the chat replies in Arabic. Skipping Latin
            # words there leaves nothing to synthesize, so the click on a user
            # message looked dead next to a working model reply.
            read_latin_words = True
        latin_only = (
            bool(settings.get("speech_latin_only", False))
            and response_language.casefold().split("-", 1)[0] == "ar"
        )
        stream_audio = engine == "edge"
        if stream_audio and self._speech_stream_server is None:
            try:
                self._speech_stream_server = AudioStreamServer()
            except (OSError, RuntimeError) as error:
                self.context_notice.setText(f"Read aloud playback failed: {error}")
                self.context_notice.show()
                self._finish_speech()
                return
        worker = SpeechWorker(
            self._speech_text,
            self,
            rate=DEFAULT_SPEECH_RATE,
            voice=voice,
            automatic_voice=bool(
                settings.get("automatic_speech_voice", False)),
            target_language=response_language,
            fast=bool(settings.get("fast_mode", True)),
            continuous_stream=True,
            stream_audio=stream_audio,
            stream_server=self._speech_stream_server if stream_audio else None,
            read_latin_words=read_latin_words,
            latin_only=latin_only,
            glossary=(
                learn_latin_pairs(self._speech_text) if latin_only else None),
            engine=engine,
            gemini_api_key=api_key,
            gemini_voice=str(settings.get("gemini_tts_voice") or "Kore"),
        )
        self._speech_worker = worker
        worker.segment_stream_ready.connect(self._on_speech_stream_ready)
        worker.word_boundary_ready.connect(self._on_speech_word_boundary_ready)
        worker.segment_ready.connect(self._on_speech_segment_ready)
        worker.word_boundaries.connect(self._on_speech_word_boundaries)
        worker.failed.connect(self._on_speech_failed)
        worker.finished.connect(self._on_speech_worker_finished)
        worker.start()

    def _read_latest_chat_aloud(self) -> None:
        if self._speech_active:
            # The button is the resume control while paused; while playing
            # it stays disabled, so a click here only resumes.
            if self._speech_paused:
                self._resume_speech()
            return
        resume_position = self._speech_resume_position
        if resume_position is not None:
            # Read aloud after Stop continues at the word after the one
            # that was stopped on, not from the beginning of the message.
            message = self._transcript_message_at_position(resume_position)
            if (
                message is not None
                and message[1] == self._speech_resume_message_start
            ):
                self._start_speech_from_position(resume_position)
                return
            self._speech_resume_position = None
            self._speech_resume_message_start = None
        blocks = self._transcript_blocks(self.transcript.document())
        for segment in reversed(self._document_segments(blocks)):
            if segment["role"] == "assistant" and segment["blocks"]:
                self._start_speech_from_position(
                    segment["blocks"][0].position())
                return

    def _on_speech_segment_ready(self, index: int, path: str) -> None:
        worker = self.sender()
        if worker is not self._speech_worker or not self._speech_active:
            release_speech_file(path)
            return
        self._speech_paths[index] = path
        if self._speech_playing_stream:
            # Keep the live response playing. This completed file is for
            # word seeking/recovery; switching to it here creates a pause.
            if ((getattr(worker, "disconnected_segments", set())
                 or self._speech_stream_failed)
                    and not self._speech_paused):
                self._recover_speech_stream()
            return
        if index == self._speech_index and not self._speech_paused:
            self._play_speech_segment(path)

    def _on_speech_stream_ready(self, index: int, url: str) -> None:
        if self.sender() is not self._speech_worker or not self._speech_active:
            return
        self._speech_playing_stream = True
        self._speech_index = index
        self._speech_last_position_ms = 0
        self._player.setSource(QUrl(url))
        if not self._speech_paused:
            self._player.play()

    def _on_speech_word_boundary_ready(self, index: int, boundary: tuple) -> None:
        if self.sender() is not self._speech_worker or not self._speech_active:
            return
        self._speech_boundaries.setdefault(index, []).append(boundary)
        self._update_speech_highlight(self._player.position())

    def _on_speech_word_boundaries(
        self, index: int, boundaries: list[tuple[int, int, int, int]]
    ) -> None:
        if self.sender() is self._speech_worker and self._speech_active:
            self._speech_boundaries[index] = boundaries
            self._update_speech_highlight(self._player.position())

    def _try_play_cached_message(
        self,
        role: str,
        speech_text: str,
        document_start: int,
        excluded_ranges: list,
        message_start: int,
        click_offset: int,
    ) -> bool:
        """Start a message from the joined disk cache, seeking to a word.

        Returns True when a complete cached read was found and playback began;
        False lets the normal synthesis path run. This is what makes repeated
        word/background clicks in Chat instant and avoids re-synthesizing text
        the app already prepared.
        """
        if not speech_text or not speech_text.strip():
            return False
        try:
            settings = dict(self._settings_provider())
            engine = str(settings.get("speech_engine", "edge"))
            api_key = str(settings.get("gemini_key") or "")
            if engine != "edge" or not speech_available(engine, api_key):
                return False
            target_language = str(settings.get("target_language", "ar"))
            response_language = str(
                settings.get("chat_reply_language", target_language)
                if settings.get("chat_reply_language_only", False)
                else target_language)
            configured_voice = settings.get("speech_voice")
            voice = (
                configured_voice
                if isinstance(configured_voice, str) and configured_voice
                else ARABIC_VOICE
            )
            read_latin_words = bool(
                settings.get("speech_read_latin_words", False))
            if role == "user" and _LATIN_LETTER.search(speech_text):
                read_latin_words = True
            latin_only = (
                bool(settings.get("speech_latin_only", False))
                and response_language.casefold().split("-", 1)[0] == "ar"
            )
            joined = load_joined_speech_cache(
                speech_text,
                rate=DEFAULT_SPEECH_RATE,
                voice=voice,
                automatic_voice=bool(
                    settings.get("automatic_speech_voice", False)),
                target_language=response_language,
                fast=bool(settings.get("fast_mode", True)),
                read_latin_words=read_latin_words,
                latin_only=latin_only,
                glossary=(
                    learn_latin_pairs(speech_text) if latin_only else None),
                engine=engine,
                gemini_api_key=api_key,
                gemini_voice=str(
                    settings.get("gemini_tts_voice") or "Kore"),
            )
            if not (isinstance(joined, tuple) and len(joined) == 2):
                return False
            audio, boundaries = joined
            if (
                not isinstance(audio, (bytes, bytearray))
                or not isinstance(boundaries, list)
                or not boundaries
            ):
                return False
        except Exception:
            log.exception("Chat cached-message probe failed")
            return False

        try:
            path = create_speech_file(bytes(audio))
        except OSError:
            return False

        start_ms = 0
        initial_range = None
        position = max(0, min(int(click_offset), len(speech_text)))
        for start_tick, _duration, source_start, source_end in boundaries:
            if source_start <= position < source_end:
                start_ms = max(0, start_tick // 10_000)
                initial_range = (source_start, source_end)
                break
        if initial_range is None:
            first = boundaries[0]
            initial_range = (first[2], first[3])

        self._stop_speech()
        if self._speech_started_callback is not None:
            self._speech_started_callback()
        self._speech_text = speech_text
        self._speech_document_start = document_start
        self._speech_excluded_ranges = excluded_ranges
        self._speech_message_start = message_start
        self._speech_resume_position = None
        self._speech_resume_message_start = None
        self._speech_index = 0
        self._speech_paths = {0: path}
        self._speech_boundaries = {0: boundaries}
        self._speech_active = True
        self._speech_paused = False
        self._speech_error = None
        self._speech_playing_stream = False
        self._speech_stream_end_pending = False
        self._speech_stream_recovered = False
        self._speech_stream_failed = False
        self._speech_last_position_ms = start_ms
        self._speech_stream_recovery_attempts = 0
        self._player.setPlaybackRate(self._speech_rate)
        self._highlight_speech_range(*initial_range)
        self._play_speech_segment(path, start_ms)
        self._sync_speech_controls()
        return True

    def _play_speech_segment(self, path: str, position_ms: int = 0) -> None:
        self._speech_playing_stream = False
        self._speech_stream_end_pending = False
        self._speech_last_position_ms = position_ms
        source = QUrl.fromLocalFile(path)
        self._speech_pending_position_ms = position_ms or None
        self._speech_pending_source = source if position_ms else None
        if self._speech_stream_server is not None:
            self._speech_stream_server.abort_all()
        self._player.setSource(source)
        if position_ms and self._player.mediaStatus() in (
            QMediaPlayer.MediaStatus.LoadedMedia,
            QMediaPlayer.MediaStatus.BufferedMedia,
        ):
            self._player.setPosition(position_ms)
            self._speech_pending_position_ms = None
            self._speech_pending_source = None
        self._player.play()

    def _on_speech_media_status_changed(self, status) -> None:
        if (self._speech_pending_position_ms is not None
                and self._player.source() == self._speech_pending_source
                and status in (QMediaPlayer.MediaStatus.LoadedMedia,
                               QMediaPlayer.MediaStatus.BufferedMedia)):
            self._player.setPosition(self._speech_pending_position_ms)
            self._speech_pending_position_ms = None
            self._speech_pending_source = None
        if (
            not self._speech_active
            or status != QMediaPlayer.MediaStatus.EndOfMedia
        ):
            return
        if self._speech_playing_stream:
            self._speech_stream_end_pending = True
            if not self._speech_paused:
                self._resolve_speech_stream_end()
            return
        if self._speech_paused:
            return
        completed_path = self._speech_paths.pop(self._speech_index, None)
        self._speech_boundaries.pop(self._speech_index, None)
        self._speech_index += 1
        if completed_path is not None:
            self._player.setSource(QUrl())
            release_speech_file(completed_path)
        next_path = self._speech_paths.get(self._speech_index)
        if next_path is not None:
            self._play_speech_segment(next_path)
        elif self._speech_worker is None or not self._speech_worker.isRunning():
            self._finish_speech()

    def _on_speech_failed(self, error: str) -> None:
        if self.sender() is not self._speech_worker:
            return
        if is_no_audio_error(error):
            # Retries already happened; never show this transient message.
            self._speech_error = None
            self._finish_speech()
            return
        self._speech_error = error
        self.context_notice.setText(f"Read aloud failed: {error}")
        self.context_notice.show()
        if self._player.playbackState() != QMediaPlayer.PlaybackState.PlayingState:
            self._finish_speech()

    def _on_speech_player_error(self, error, message: str) -> None:
        if error == QMediaPlayer.Error.NoError:
            return
        if self._speech_active and self._speech_playing_stream:
            self._speech_stream_failed = True
            self._speech_stream_end_pending = True
            if not self._speech_paused:
                self._recover_speech_stream()
            return
        self.context_notice.setText(f"Read aloud playback failed: {message}")
        self.context_notice.show()
        self._finish_speech()

    def _on_speech_worker_finished(self) -> None:
        worker = self.sender()
        if not isinstance(worker, SpeechWorker):
            return
        if worker is not self._speech_worker:
            worker.cleanup_output()
            worker.deleteLater()
            return
        if worker.isInterruptionRequested():
            worker.cleanup_output()
            self._speech_worker = None
            worker.deleteLater()
            return
        if self._speech_paused:
            return
        if self._speech_active and self._speech_playing_stream:
            if self._speech_stream_end_pending:
                self._resolve_speech_stream_end()
            return
        if not self._speech_active:
            self._speech_worker = None
            self._clear_speech_output(worker)
        elif self._player.playbackState() != QMediaPlayer.PlaybackState.PlayingState:
            next_path = self._speech_paths.get(self._speech_index)
            if next_path is not None:
                self._play_speech_segment(next_path)
            else:
                self._finish_speech()

    def _update_speech_highlight(self, position_ms: int = 0) -> None:
        if not self._speech_active or self._speech_document_start is None:
            return
        if position_ms > 0:
            self._speech_last_position_ms = position_ms
        boundaries = self._speech_boundaries.get(self._speech_index, [])
        index = bisect_right(boundaries, position_ms * 10_000, key=lambda b: b[0]) - 1
        if index >= 0:
            selected = boundaries[index]
            self._highlight_speech_range(selected[2], selected[3])

    def _highlight_speech_range(self, start: int, end: int) -> None:
        if self._speech_document_start is None:
            return
        selections = []
        for piece_start, piece_end in split_highlight_ranges(
            start, end, self._speech_excluded_ranges
        ):
            cursor = QTextCursor(self.transcript.document())
            cursor.setPosition(
                self._speech_document_start
                + python_to_qt_position(self._speech_text, piece_start))
            cursor.setPosition(
                self._speech_document_start
                + python_to_qt_position(self._speech_text, piece_end),
                QTextCursor.MoveMode.KeepAnchor)
            selection = QTextEdit.ExtraSelection()
            selection.cursor = cursor
            text_format = QTextCharFormat()
            text_format.setBackground(self._speech_highlight_background)
            # No foreground override: glyphs keep their own colors over the
            # translucent wash, so light text stays readable on dark themes
            # and colored spans (links/code) keep their color.
            selection.format = text_format
            selections.append(selection)
        self.transcript.setExtraSelections(selections)
        if selections:
            self._center_cursor_in_transcript(selections[0].cursor)

    def _sync_speech_controls(self) -> None:
        # A routed translation (Chat Tr. mode) is a readable reply too: its
        # entry role is "translation", not "assistant", and excluding it left
        # Read aloud permanently disabled in that mode.
        has_readable_reply = any(
            role in {"assistant", "translation"} and text.strip()
            for role, text in self._entries
        )
        settings = self._settings_provider()
        engine = str(settings.get("speech_engine", "edge"))
        available = speech_available(
            engine, str(settings.get("gemini_key") or ""))
        # While paused the button stays usable so a click resumes the read
        # from the last spoken word instead of leaving it frozen.
        self.read_aloud_button.setEnabled(
            has_readable_reply
            and available
            and (not self._speech_active or self._speech_paused))
        self.stop_speech_button.setEnabled(self._speech_active)
        if not available:
            tooltip = speech_missing_message(engine)
        elif self._speech_active and self._speech_paused:
            tooltip = "Resume reading aloud"
        elif not self._speech_active and self._speech_resume_position is not None:
            tooltip = "Resume reading aloud from the last word"
        else:
            tooltip = "Read the latest chat response aloud"
        self.read_aloud_button.setToolTip(tooltip)

    def _pause_speech(self) -> None:
        if not self._speech_active or self._speech_paused:
            return
        self._speech_paused = True
        if self._player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self._player.pause()
        self._sync_speech_controls()

    def _resume_speech(self) -> None:
        if not self._speech_active or not self._speech_paused:
            return
        self._speech_paused = False
        if self._speech_playing_stream:
            if self._speech_stream_end_pending:
                self._resolve_speech_stream_end()
            else:
                self._player.play()
            self._sync_speech_controls()
            return
        state = self._player.playbackState()
        if state == QMediaPlayer.PlaybackState.PausedState:
            self._player.play()
        elif state != QMediaPlayer.PlaybackState.PlayingState:
            path = self._speech_paths.get(self._speech_index)
            if path is not None:
                self._play_speech_segment(path)
            elif self._speech_worker is None or not self._speech_worker.isRunning():
                self._finish_speech()
        self._sync_speech_controls()

    def _capture_speech_resume_position(self) -> None:
        """Remember the word after the one being spoken, for Read aloud."""
        if (
            not self._speech_active
            or self._speech_document_start is None
            or not self._speech_text
        ):
            return
        current = self._current_speech_offset()
        resume_offset = current
        for _tick, _duration, source_start, _source_end in (
            self._speech_boundaries.get(self._speech_index, [])
        ):
            if source_start > current:
                resume_offset = source_start
                break
        if resume_offset >= len(self._speech_text):
            self._speech_resume_position = None
            self._speech_resume_message_start = None
            return
        self._speech_resume_position = (
            self._speech_document_start
            + python_to_qt_position(self._speech_text, resume_offset)
        )
        self._speech_resume_message_start = self._speech_message_start

    def _stop_speech(self) -> None:
        # A background prefetch synthesizes on the shared Edge connection:
        # leaving it running makes a following Read Aloud wait for the
        # rest of its current part (seconds). Starting/stopping speech
        # here supersedes any prefetch, exactly like the popup does.
        self._cancel_routed_speech_prefetch()
        self._capture_speech_resume_position()
        worker = self._speech_worker
        self._speech_active = False
        self._speech_paused = False
        self._reset_speech_stream()
        self._speech_document_start = None
        self._speech_message_start = None
        self._speech_excluded_ranges = []
        self.transcript.setExtraSelections([])
        self._speech_follow_suspended = False
        self._last_highlight_cursor = None
        self._speech_follow_resume_timer.stop()
        self._player.stop()
        self._player.setSource(QUrl())
        self._clear_speech_files()
        self._sync_speech_controls()
        if worker is not None:
            self._speech_worker = None
            if worker.isRunning():
                worker.requestInterruption()
            else:
                self._clear_speech_output(worker)

    def _finish_speech(self) -> None:
        self._speech_active = False
        self._speech_paused = False
        self._speech_resume_position = None
        self._speech_resume_message_start = None
        self._reset_speech_stream()
        self._speech_document_start = None
        self._speech_message_start = None
        self._speech_excluded_ranges = []
        self.transcript.setExtraSelections([])
        self._speech_follow_suspended = False
        self._last_highlight_cursor = None
        self._speech_follow_resume_timer.stop()
        self._player.stop()
        self._player.setSource(QUrl())
        self._clear_speech_files()
        self._sync_speech_controls()
        worker = self._speech_worker
        if worker is not None and not worker.isRunning():
            self._speech_worker = None
            self._clear_speech_output(worker)

    def _reset_speech_stream(self) -> None:
        self._speech_playing_stream = False
        self._speech_stream_end_pending = False
        self._speech_pending_position_ms = None
        self._speech_pending_source = None
        if self._speech_stream_server is not None:
            self._speech_stream_server.abort_all()

    def _resolve_speech_stream_end(self) -> None:
        worker = self._speech_worker
        if worker is not None and worker.isRunning():
            return  # Let synthesis finish before deciding whether EOF is final.
        if self._speech_error:
            self._finish_speech()
        elif (worker is not None and worker.synthesis_completed
              and not worker.disconnected_segments
              and not self._speech_stream_failed):
            self._finish_speech()
        else:
            self._recover_speech_stream()

    def _current_speech_offset(self) -> int:
        """Speech-text offset of the word currently being read."""
        position_ticks = self._player.position() * 10_000
        boundaries = self._speech_boundaries.get(self._speech_index, [])
        next_start: int | None = None
        for start, duration, source_start, _ in boundaries:
            if start <= position_ticks < start + duration:
                return source_start
            if start > position_ticks:
                next_start = source_start
                break
        return (next_start if next_start is not None else
                boundaries[-1][2] if boundaries else 0)

    def _recover_speech_stream(self) -> None:
        path = self._speech_paths.get(self._speech_index)
        if path is not None and not self._speech_stream_recovered:
            self._speech_stream_recovered = True
            self._play_speech_segment(
                path, max(self._player.position(), self._speech_last_position_ms))
        elif self._speech_worker is not None and self._speech_worker.isRunning():
            self._speech_stream_end_pending = True
        elif (self._speech_document_start is not None
                and self._speech_stream_recovery_attempts < 3
                and self._current_speech_offset() < len(self._speech_text)):
            # Stream cut before the segment file existed: resume synthesis
            # from the current word instead of dying mid-text. Bounded, so
            # a permanently broken stream still ends instead of looping.
            self._speech_stream_recovery_attempts += 1
            doc_position = self._speech_document_start + python_to_qt_position(
                self._speech_text, self._current_speech_offset())
            self._start_speech_from_position(doc_position, resume=True)
        else:
            self.context_notice.setText("Read aloud playback failed: audio stream interrupted.")
            self.context_notice.show()
            self._finish_speech()

    def _clear_speech_files(self) -> None:
        for path in set(self._speech_paths.values()):
            release_speech_file(path)
        self._speech_paths.clear()
        self._speech_boundaries.clear()

    @staticmethod
    def _clear_speech_output(worker: SpeechWorker) -> None:
        worker.cleanup_output()
        worker.deleteLater()

    @property
    def is_busy(self) -> bool:
        return self._worker is not None and self._worker.isRunning()

    @property
    def is_speech_busy(self) -> bool:
        return (
            self._speech_worker is not None
            and self._speech_worker.isRunning()
        )

    def stop_speech(self) -> None:
        self._stop_speech()

    def reset_speech_for_voice_change(self) -> None:
        """Drop the current/resumable read after the user picks another voice.

        The voice is read fresh for every synthesis and the disk cache is
        keyed by it, but Stop keeps a resume word and the previous session's
        segments/player state, so a quick Stop -> Read aloud could continue
        the prepared old-voice read. A full stop plus clearing the resume
        bookmark and session text makes the next Read aloud start a new
        synthesis in the newly selected voice. Safe to call when idle.
        """
        self._stop_speech()
        # _stop_speech captures a resume position; discard it deliberately so
        # the next Read starts a fresh message with the new voice.
        self._speech_resume_position = None
        self._speech_resume_message_start = None
        self._speech_text = ""
        self._speech_index = 0
        self._speech_paused = False
        self._sync_speech_controls()

    def shutdown(self) -> None:
        """Stop playback and ask every owned worker, including superseded ones, to stop."""
        from PySide6.QtCore import QThread
        self._shutting_down = True
        self._streaming_timer.stop()
        self._stop_speech()
        if self._speech_stream_server is not None:
            self._speech_stream_server.close()
            self._speech_stream_server = None
        for worker in self.findChildren(QThread):
            if worker.isRunning():
                worker.requestInterruption()
