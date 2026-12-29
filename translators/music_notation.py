"""Compact music-example notation: parse source notation and canonicalize.

Translated music examples arrive in fenced ``music`` blocks.  New translations
are written by the model in the compact one-line ``CAPIO-MUSIC`` notation;
older blocks in condensed MusiXTeX/LilyPond style are still understood.  The
chat and popup replace a parsed block with a small engraved staff instead of a
wall of code, while the block remains a code block for speech/highlight
skipping.

This module is pure Python (no Qt imports): :mod:`popup.music_render` draws the
canonical :class:`MusicExample` produced here.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import re

MUSIC_TOKEN_PREFIX = "CAPIO-MUSIC"

_LETTERS = "CDEFGAB"
_LETTER_INDEX = {letter: index for index, letter in enumerate(_LETTERS)}
_DURATIONS = {"1": 1, "2": 2, "4": 4, "8": 8, "16": 16, "32": 32}


@dataclass(frozen=True)
class MusicPitch:
    letter: str  # uppercase A-G
    accidental: int = 0  # -2..2
    octave: int = 4


@dataclass
class MusicNote:
    pitches: list[MusicPitch] = field(default_factory=list)  # empty = rest
    duration: int = 4  # 1, 2, 4, 8, 16, 32
    dotted: bool = False

    @property
    def is_rest(self) -> bool:
        return not self.pitches


@dataclass
class MusicExample:
    clef: str = "treble"
    meter: str = ""
    key: int = 0
    measures: list[list[MusicNote]] = field(default_factory=list)
    # Printed labels around the example (Roman numerals, figured bass,
    # comments), kept verbatim after the notes field.
    labels: str = ""

    @property
    def notes(self) -> list[MusicNote]:
        return [note for measure in self.measures for note in measure]

    @property
    def has_notes(self) -> bool:
        return any(not note.is_rest for note in self.notes)


def _diatonic_to_pitch(value: int, accidental: int = 0) -> MusicPitch:
    octave, index = divmod(value, 7)
    return MusicPitch(_LETTERS[index], accidental, octave)


def _accidental_value(symbol: str) -> int:
    return {
        "": 0, "#": 1, "♯": 1, "##": 2, "x": 2,
        "b": -1, "♭": -1, "bb": -2, "♭♭": -2,
        "n": 0, "♮": 0, "=": 0,
    }.get(symbol, 0)


def _format_pitch(pitch: MusicPitch) -> str:
    if pitch.accidental > 0:
        accidental = "#" * pitch.accidental
    elif pitch.accidental < 0:
        accidental = "b" * (-pitch.accidental)
    else:
        accidental = ""
    return f"{pitch.letter}{accidental}{pitch.octave}"


def _format_note(note: MusicNote) -> str:
    if note.is_rest:
        body = "r"
    else:
        body = "+".join(_format_pitch(pitch) for pitch in note.pitches)
    duration = f":{note.duration}"
    if note.dotted:
        duration += "."
    return body + duration


def example_to_token(example: MusicExample) -> str:
    """Serialize an example into the compact one-line token."""
    parts = [f"clef={example.clef or 'treble'}"]
    if example.meter:
        parts.append(f"meter={example.meter}")
    if example.key:
        parts.append(f"key={example.key}")
    measures = []
    for measure in example.measures:
        if not measure:
            continue
        measures.append(" ".join(_format_note(note) for note in measure))
    notes = " | ".join(measures)
    if notes:
        parts.append(f"notes={notes}")
    if example.labels:
        parts.append(f"labels={example.labels}")
    return MUSIC_TOKEN_PREFIX + ":" + ";".join(parts)


def _parse_pitch(text: str, default_octave: int = 4) -> MusicPitch | None:
    match = re.fullmatch(r"([A-Ga-g])(##|bb|#|b|♯♯|♭♭|♯|♭|♮|n|x)?(-?\d)?", text)
    if not match:
        return None
    letter, accidental, octave = match.groups()
    return MusicPitch(
        letter.upper(),
        _accidental_value(accidental or ""),
        int(octave) if octave is not None else default_octave,
    )


def _parse_note_token(
    token: str, default_duration: int = 4, default_octave: int = 4,
) -> MusicNote | None:
    token = token.strip()
    if not token:
        return None
    body = token
    duration = default_duration
    dotted = False
    if ":" in body:
        body, spec = body.rsplit(":", 1)
        match = re.fullmatch(r"(\d+)(\.?)", spec)
        if not match:
            return None
        duration = _DURATIONS.get(match.group(1))
        if duration is None:
            return None
        dotted = bool(match.group(2))
    if body.lower() in {"r", "rest"}:
        return MusicNote([], duration, dotted)
    pitches: list[MusicPitch] = []
    for part in body.split("+"):
        pitch = _parse_pitch(part.strip(), default_octave)
        if pitch is None:
            return None
        pitches.append(pitch)
    if not pitches:
        return None
    return MusicNote(pitches, duration, dotted)


def _split_notes_into_measures(
    notes_field: str, default_duration: int = 4,
) -> list[list[MusicNote]] | None:
    prepared = re.sub(r"\s*\|\s*", " | ", notes_field.strip())
    measures: list[list[MusicNote]] = []
    current: list[MusicNote] = []
    for token in prepared.split():
        if token == "|":
            if current:
                measures.append(current)
                current = []
            continue
        leading_bar = token.startswith("|")
        trailing_bar = token.endswith("|")
        token = token.strip("|")
        if leading_bar and current:
            measures.append(current)
            current = []
        for piece in token.split(","):
            if not piece:
                continue
            note = _parse_note_token(piece, default_duration)
            if note is None:
                return None
            current.append(note)
        if trailing_bar and current:
            measures.append(current)
            current = []
    if current:
        measures.append(current)
    return measures or None


def _parse_canonical(body: str) -> MusicExample | None:
    text = body.strip()
    if MUSIC_TOKEN_PREFIX.lower() not in text.lower():
        return None
    index = text.upper().find(MUSIC_TOKEN_PREFIX)
    text = text[index + len(MUSIC_TOKEN_PREFIX):].lstrip(": \t")
    text = text.splitlines()[0].strip()
    if not text:
        return None
    example = MusicExample()
    notes_field = ""
    for field_part in text.split(";"):
        field_part = field_part.strip()
        if not field_part:
            continue
        if "=" not in field_part:
            return None
        key, value = field_part.split("=", 1)
        key = key.strip().lower()
        value = value.strip()
        if key == "clef":
            clef = value.lower()
            mapping = {
                "g": "treble", "f": "bass", "c": "alto",
                "soprano": "treble", "baritone": "bass",
            }
            example.clef = mapping.get(clef, clef if clef in {
                "treble", "bass", "alto", "tenor"} else "treble")
        elif key == "meter":
            example.meter = value.replace(" ", "")
            if not re.fullmatch(r"\d+/\d+|[Cc]", example.meter):
                return None
        elif key == "key":
            try:
                example.key = max(-7, min(7, int(value)))
            except ValueError:
                return None
        elif key == "notes":
            notes_field = value
        elif key == "labels":
            example.labels = value
        else:
            return None
    if not notes_field:
        return None
    measures = _split_notes_into_measures(notes_field)
    if not measures:
        return None
    example.measures = measures
    return example


def _legacy_clef(raw: str) -> str:
    match = re.search(
        r"\\setclef\s*\{?\d*\}?\s*\{?\s*\\(treble|bass|alto|tenor)\b",
        raw, re.IGNORECASE)
    if match:
        return match.group(1).lower()
    match = re.search(
        r"\\clef\s*[\(\{=]?\s*[\"']?(treble|bass|alto|tenor|[GFC])\b",
        raw, re.IGNORECASE)
    if match:
        value = match.group(1).lower()
        return {"g": "treble", "f": "bass", "c": "alto"}.get(value, value)
    match = re.search(
        r"\b(treble|bass|alto|tenor|G|F|C)\s+clef\b", raw, re.IGNORECASE)
    if match:
        value = match.group(1).lower()
        return {"g": "treble", "f": "bass", "c": "alto"}.get(value, value)
    match = re.search(
        r"\bclef\s*[\(\{=]?\s*[\"']?(treble|bass|alto|tenor)\b",
        raw, re.IGNORECASE)
    if match:
        return match.group(1).lower()
    match = re.search(r"\\setclef\s*\{?\d+\}?\s*\{?(\d)\}?", raw)
    if match:
        return {"0": "treble", "3": "alto", "4": "tenor",
                "6": "bass"}.get(match.group(1), "treble")
    if re.search(r"\\setclef\s*\{?\d*\}?\s*\{?\s*bass\b", raw, re.I):
        return "bass"
    return "treble"


def _legacy_meter(raw: str) -> str:
    match = re.search(
        r"\\meterfrac\s*\{?\s*(\d)\s*\}?\s*\{?\s*(\d)\b", raw, re.I)
    if match:
        return f"{match.group(1)}/{match.group(2)}"
    match = re.search(
        r"\\meter(?:frac)?\s*\{\s*(\d+)\s*/\s*(\d+)\s*\}", raw, re.I)
    if match:
        return f"{match.group(1)}/{match.group(2)}"
    match = re.search(
        r"\\meter(?:frac)?\s*\{\s*(\d+)\s*\}\s*\{\s*(\d+)\s*\}", raw, re.I)
    if match:
        return f"{match.group(1)}/{match.group(2)}"
    match = re.search(r"\\meter\s*\{\s*([Cc])\s*\}", raw)
    if match:
        return "C"
    match = re.search(r"\\meter([Cc])\b", raw)
    if match:
        return "C"
    match = re.search(r"\\time\s*\{?\s*(\d+)\s*/\s*(\d+)\s*\}?", raw)
    if match:
        return f"{match.group(1)}/{match.group(2)}"
    match = re.search(r"\bmeter\s*=\s*(\d+/\d+|[Cc])\b", raw)
    if match:
        value = match.group(1)
        return "C" if value.lower() == "c" else value
    match = re.search(r"\btime\s*\{?\s*(\d+)\s*/\s*(\d+)\s*\}?", raw)
    if match:
        return f"{match.group(1)}/{match.group(2)}"
    return ""


def _legacy_key(raw: str) -> int:
    match = re.search(
        r"\\(?:generalsignature|setsign\d*)\s*\{?\s*(-?\d+)\s*\}?", raw)
    if match:
        return max(-7, min(7, int(match.group(1))))
    match = re.search(r"\bkey\s*=\s*(-?\d+)\b", raw)
    if match:
        return max(-7, min(7, int(match.group(1))))
    match = re.search(
        r"\bkey\s+([A-Ga-g])([#b♯♭]?)\s+(major|minor)\b", raw, re.IGNORECASE)
    if match:
        letter = match.group(1).upper()
        accidental = _accidental_value(match.group(2) or "")
        base = {"F": -1, "C": 0, "G": 1, "D": 2, "A": 3, "E": 4, "B": 5}[letter]
        value = base + 7 * accidental
        if match.group(3).lower() == "minor":
            value -= 3
        return max(-7, min(7, value))
    return 0


def _legacy_notes_region(raw: str) -> str:
    regions = re.findall(
        r"\\(?:notes|Notes|NOtes|NOTes|NOTEs|notesp|znotes)\b(.*?)"
        r"\\en(?:otes)?\b",
        raw, re.DOTALL,
    )
    if regions:
        return " \\bar ".join(regions)
    text = re.sub(r"\\begin\{[^}]*\}|\\end\{[^}]*\}", " ", raw)
    return text


def _musix_letter_pitch(letter: str, accidental: int = 0) -> MusicPitch:
    """MusiXTeX letter pitch: a = A below middle C, c = middle C."""
    if letter.islower():
        value = 26 + (ord(letter) - ord("a"))
    else:
        value = 12 + (ord(letter) - ord("A"))
    return _diatonic_to_pitch(value, accidental)


def _command_duration(cmd: str) -> int:
    name = cmd.lower().lstrip("z")
    if name.startswith("w"):
        return 1
    if name.startswith("h"):
        return 2
    if name.startswith("cc"):
        return 16
    if name.startswith("c"):
        return 8
    if name.startswith("q"):
        return 8 if "b" in name else 4
    if name.startswith("ib") or name.startswith("tb"):
        return 8
    return 4


def _parse_musix_pitches(
    text: str, duration: int, default_octave: int = 4,
) -> list[MusicNote] | None:
    """Parse the pitch group of a MusiXTeX-like duration command."""
    text = text.strip()
    if not text:
        return None
    notes: list[MusicNote] = []
    tokens = re.findall(
        r"([\^_#b♯♭♮=><]*)\s*([A-Ga-g])([',]*)(\d*)", text)
    if not tokens:
        return None
    consumed = "".join(
        "".join(match) for match in re.findall(
            r"[\^_#b♯♭♮=><]*\s*[A-Ga-g][',]*\d*", text))
    if not consumed:
        return None
    for accidental_text, letter, marks, octave in tokens:
        accidental = 0
        for symbol in accidental_text:
            if symbol in "^#♯":
                accidental += 1
            elif symbol in "_b♭":
                accidental -= 1
            elif symbol in "<":
                accidental -= 1
            elif symbol in ">":
                accidental += 1
        shift = sum(1 if mark == "'" else -1 for mark in marks)
        pitch = MusicPitch(
            letter.upper(), accidental,
            default_octave + (int(octave) if octave else 0) + shift)
        notes.append(MusicNote([pitch], duration))
    return notes or None


_EXPLICIT_MUSIX_RE = re.compile(
    r"(?P<bar>\\(?:bar|changecontext|zbar)\b|\|)"
    r"|\\(?P<cmd>wh|ha|hu|hl|qa|qu|ql|qb|qbp|cu|cl|ca|ccu|ccl|cca|"
    r"zq|zqu|zql|zqb|zh|zha|zhu|zhl|zw|zwh|ib|ibu|ibl|ibbu|ibbl|"
    r"ibbbu|ibbbl|tbu|tbl|tbbl|tbbbu)\b\s*"
    r"(?:\{\s*(?P<braced>[^{}]*)\s*\}|(?P<single>[A-Ga-g][#b♯♭]?[',]?\d*))"
    r"|\\note\s*[\{\(]?\s*(?P<lily>[A-Ga-g])(?P<lacc>[#b♯♭♮]?)\s*[\}\)]?"
    r"\s*(?:\{\s*(?P<lilydur>[^}]*)\s*\}|(?P<lilydur2>\d+\.?))?",
    re.IGNORECASE,
)


def _lily_duration(spec: str | None) -> tuple[int, bool]:
    if not spec:
        return 4, False
    spec = spec.strip().strip("{}() ")
    dotted = spec.endswith(".") or "\\dot" in spec
    match = re.search(r"\d+", spec)
    if not match:
        return 4, dotted
    duration = _DURATIONS.get(match.group(0), 4)
    return duration, dotted


def _parse_legacy_explicit_notes(
    region: str, default_octave: int = 4,
) -> list[list[MusicNote]] | None:
    measures: list[list[MusicNote]] = []
    current: list[MusicNote] = []
    found = False
    for match in _EXPLICIT_MUSIX_RE.finditer(region):
        if match.group("bar"):
            if current:
                measures.append(current)
                current = []
            continue
        if match.group("cmd"):
            duration = _command_duration(match.group("cmd"))
            content = match.group("braced") or match.group("single") or ""
            notes = _parse_musix_pitches(
                content, duration, default_octave=default_octave)
            if notes:
                found = True
                current.extend(notes)
            continue
        if match.group("lily"):
            found = True
            letter = match.group("lily")
            accidental = _accidental_value(match.group("lacc") or "")
            pitch = MusicPitch(
                letter.upper(), accidental, default_octave)
            duration, dotted = _lily_duration(
                match.group("lilydur") or match.group("lilydur2"))
            current.append(MusicNote([pitch], duration, dotted))
    if current:
        measures.append(current)
    return measures if found else None


_LETTER_SET = frozenset("ABCDEFGabcdefg")


def _clean_scan_text(region: str) -> str:
    """Drop LaTeX commands but keep their arguments as scannable text."""
    cleaned = re.sub(r"%[^\n]*", " ", region)
    cleaned = re.sub(
        r"\\relative\s+[a-g](?:[',]*)?", " ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(
        r"\\key\s+[A-Ga-g][#b♯♭]?(?:\s*\\?(?:major|minor|maj|min))?",
        " ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(
        r"\\time\s+\d+\s*/\s*\d+", " ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(
        r"\\(?:clef)\s*[\(\{]?\s*[A-Ga-g]?\s*[A-Za-z]*\s*[\)\}]?",
        " ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(
        r"\\(?:bar|changecontext|zbar)\b", " | ", cleaned,
        flags=re.IGNORECASE)
    cleaned = re.sub(r"\\[A-Za-z]+\*?\s*", " ", cleaned)
    cleaned = cleaned.replace("{", " ").replace("}", " ")
    cleaned = cleaned.replace("&", " | ").replace("\\\\", " | ")
    return cleaned


def _parse_legacy_scanned(
    region: str, *, default_octave: int = 4,
) -> list[list[MusicNote]] | None:
    """Scan compact note streams such as ``0c0e0g02qb0c`` or LilyPond ``c4 d e``."""
    if "\\" not in region and not re.search(
        r"\d[a-gA-G]|[a-gA-G][',]*\d", region
    ):
        return None
    cleaned = _clean_scan_text(region)
    beamish = bool(re.search(r"\\?(?:ib|qb|tb|zq)[A-Za-z]*", region))
    default_duration = 8 if beamish else 4
    measures: list[list[MusicNote]] = []
    current: list[MusicNote] = []
    found = False
    pending_octave: int | None = None
    index = 0
    length = len(cleaned)

    def flush_measure() -> None:
        nonlocal current
        if current:
            measures.append(current)
            current = []

    while index < length:
        char = cleaned[index]
        if char == "|":
            flush_measure()
            pending_octave = None
            index += 1
            continue
        if char.isdigit():
            end = index
            while end < length and cleaned[end].isdigit():
                end += 1
            if end < length and cleaned[end] in _LETTER_SET:
                pending_octave = int(cleaned[index:end])
            else:
                pending_octave = None
            index = end
            continue
        if char in _LETTER_SET or char in "rR":
            # A letter inside a longer word (e.g. "treble" or "major") is
            # prose, not a pitch.
            if index > 0 and cleaned[index - 1].isalpha():
                index += 1
                continue
            end = index + 1
            while end < length and cleaned[end].isalpha():
                end += 1
            word = cleaned[index:end]
            is_rest = word in {"r", "R"}
            letter = char
            accidental = 0
            consumed = index + 1
            if not is_rest:
                if len(word) > 1:
                    suffix = word[1:].lower()
                    if suffix in {"is", "s"}:
                        accidental = 1
                        consumed = end
                    elif suffix == "isis":
                        accidental = 2
                        consumed = end
                    elif suffix in {"es", "ses"}:
                        accidental = -1
                        consumed = end
                    elif suffix == "eses":
                        accidental = -2
                        consumed = end
                    else:
                        if len(word) > 3:
                            # Prose (a table heading or chord label), not notes.
                            return None
                        # Stray letters from compact pseudo-notation (qb, etc.).
                        index = end
                        pending_octave = None
                        continue
            # Characters directly after the alpha run may be accidentals
            # (#, b after a note letter), octave marks, or a duration.
            while consumed < length and cleaned[consumed] in "#♯♭♮b_^":
                symbol = cleaned[consumed]
                if symbol in "#♯^":
                    accidental += 1
                elif symbol in "♭b_":
                    accidental -= 1
                elif symbol == "♮":
                    accidental = 0
                consumed += 1
            octave_shift = 0
            while consumed < length and cleaned[consumed] in "',":
                octave_shift += 1 if cleaned[consumed] == "'" else -1
                consumed += 1
            duration = default_duration
            dotted = False
            if not is_rest and consumed < length and cleaned[consumed].isdigit() and cleaned[consumed] != "0":
                dur_end = consumed
                while dur_end < length and cleaned[dur_end].isdigit():
                    dur_end += 1
                duration = _DURATIONS.get(cleaned[consumed:dur_end], default_duration)
                consumed = dur_end
                if consumed < length and cleaned[consumed] == ".":
                    dotted = True
                    consumed += 1
            if is_rest:
                current.append(MusicNote([], duration, dotted))
            else:
                base = (
                    default_octave + pending_octave
                    if pending_octave is not None
                    else default_octave + octave_shift
                )
                pitch = MusicPitch(letter.upper(), accidental, base)
                current.append(MusicNote([pitch], duration, dotted))
            found = True
            pending_octave = None
            index = consumed
            continue
        if not char.isspace():
            pending_octave = None
        index += 1
    flush_measure()
    return measures if found else None


def _parse_plain_note_sequence(
    raw: str, *, default_octave: int = 4,
) -> list[list[MusicNote]] | None:
    """Accept a simple ``C D E F# G | A:2 C:1`` note-name listing."""
    text = raw.strip()
    if not text or "\\" in text or "&" in text:
        return None
    tokens = re.split(r"[\s,]+", text)
    notes_found = 0
    measures: list[list[MusicNote]] = []
    current: list[MusicNote] = []
    for token in tokens:
        if not token:
            continue
        if token == "|":
            if current:
                measures.append(current)
                current = []
            continue
        if token.endswith("|"):
            token = token.rstrip("|")
            trailing_bar = True
        else:
            trailing_bar = False
        if token.startswith("|"):
            token = token.lstrip("|")
        if not re.fullmatch(
            r"(?:[A-Ga-g](?:##|bb|#|b|♯|♭|♮)?\d?(?::\d+\.?)?|r(?::\d+\.?)?)",
            token,
        ):
            return None
        note = _parse_note_token(token, default_octave=default_octave)
        if note is None:
            return None
        if not note.is_rest:
            notes_found += 1
        current.append(note)
        if trailing_bar and current:
            measures.append(current)
            current = []
    if current:
        measures.append(current)
    if notes_found == 0:
        return None
    return measures


def _legacy_looks_like_notation(raw: str) -> bool:
    if "\\" in raw:
        return True
    return bool(re.search(r"[A-Ga-g][#b♯♭]?\d", raw))


def _parse_plain_lilypond(
    raw: str,
) -> list[list[MusicNote]] | None:
    """Parse backslash-free LilyPond lines (``clef treble`` headers plus
    notes like ``g'4 e'8 r | c'2 |``).

    Octave marks are LilyPond absolute: unmarked is octave 3, each ``'``
    adds one and each ``,`` subtracts one (``c'`` is middle C, C4).
    Scaffolding/header words are dropped first; any remaining token that
    is not a note, rest, chord, bar or tie rejects the whole block.
    """
    text = raw.strip()
    if not text or "\\" in text:
        return None
    text = re.sub(r"(?i)\bnew\s+Staff(?:Group)?\b", " ", text)
    text = re.sub(r"(?i)\bStaffGroup\b", " ", text)
    # Header directives only at a line start or right after an opening
    # brace: a mid-line word like "Clef" in prose/table text must not be
    # stripped into a fake pitch.
    text = re.sub(
        r"(?im)(^|[{\n])(\s*key\s+[A-Ga-g][#b♯♭]?\s+(?:major|minor)\b)",
        r"\1", text)
    text = re.sub(
        r"(?im)(^|[{\n])(\s*time\s+\d+\s*/\s*\d+)", r"\1", text)
    text = re.sub(
        r"(?im)(^|[{\n])(\s*clef\s*[\(\{]?\s*[A-Za-z]*\s*[\)\}]?)",
        r"\1", text)
    text = re.sub(r'(?im)^[ \t]*bar\s+"[^"]*"', " | ", text)
    text = text.replace("<<", " ").replace(">>", " ")
    text = re.sub(
        r"<([^>]*)>",
        lambda m: "<" + "".join(m.group(1).split()) + ">", text)
    text = text.replace("{", " ").replace("}", " ")
    pitch_re = r"([A-Ga-g])(isis|eses|is|es|##|bb|#|b|♯♯|♭♭|♯|♭|♮)?([',]*)"

    def octave_of(marks: str) -> int:
        return 3 + marks.count("'") - marks.count(",")

    measures: list[list[MusicNote]] = []
    current: list[MusicNote] = []
    last_duration = 4
    found = False
    for token in text.split():
        if token == "|":
            if current:
                measures.append(current)
                current = []
            continue
        if token == "~":
            continue
        dotted = False
        if token.startswith("<"):
            match = re.fullmatch(r"<(.+?)>(\d*)(\.?)", token)
            if not match:
                return None
            inside, dur_s, dot = match.groups()
            pitches: list[MusicPitch] = []
            pos = 0
            while pos < len(inside):
                pm = re.match(pitch_re, inside[pos:])
                if not pm:
                    return None
                letter, acc, marks = pm.groups()
                pitches.append(MusicPitch(
                    letter.upper(), _accidental_value(acc or ""),
                    octave_of(marks)))
                pos += pm.end()
            if not pitches:
                return None
            if dur_s and dur_s not in _DURATIONS:
                return None
            duration = _DURATIONS.get(dur_s, last_duration) if dur_s else last_duration
            current.append(MusicNote(pitches, duration, bool(dot)))
            last_duration = duration
            found = True
            continue
        match = re.fullmatch(
            r"([A-Ga-gRr])"
            r"(isis|eses|is|es|##|bb|#|b|♯♯|♭♭|♯|♭|♮)?([',]*)(\d*)(\.?)",
            token)
        if not match:
            return None
        letter, acc, marks, dur_s, dot = match.groups()
        if dur_s and dur_s not in _DURATIONS:
            return None
        duration = _DURATIONS.get(dur_s, last_duration) if dur_s else last_duration
        if letter in "Rr":
            if acc:
                return None
            current.append(MusicNote([], duration, bool(dot)))
        else:
            current.append(MusicNote(
                [MusicPitch(
                    letter.upper(), _accidental_value(acc or ""),
                    octave_of(marks))],
                duration, bool(dot)))
            found = True
        last_duration = duration
    if current:
        measures.append(current)
    return measures if found else None


def _parse_legacy(raw: str) -> MusicExample | None:
    text = raw.strip()
    if not text:
        return None
    clef = _legacy_clef(text)
    default_octave = 3 if clef == "bass" else 4
    measures: list[list[MusicNote]] | None = None
    # Plain whitespace-separated note names (``C4 D4 E4``) are unambiguous
    # only while scanning plain text; prefer them before the generic scanner.
    if "\\" not in text and "&" not in text:
        measures = _parse_plain_note_sequence(
            text, default_octave=default_octave)
    if not measures and "\\" not in text:
        measures = _parse_plain_lilypond(text)
    if not measures and _legacy_looks_like_notation(text):
        region = _legacy_notes_region(text)
        measures = _parse_legacy_explicit_notes(
            region, default_octave=default_octave)
        if not measures or not any(n for m in measures for n in m):
            measures = _parse_plain_note_sequence(
                region, default_octave=default_octave)
            if not measures:
                measures = _parse_legacy_scanned(
                    region, default_octave=default_octave)
            if not measures or not any(n for m in measures for n in m):
                measures = _parse_legacy_scanned(
                    text, default_octave=default_octave)
    if not measures:
        measures = _parse_plain_note_sequence(
            text, default_octave=default_octave)
        if not measures:
            region = _legacy_notes_region(text)
            measures = _parse_plain_note_sequence(
                region, default_octave=default_octave)
    if not measures:
        return None
    example = MusicExample(
        clef=clef,
        meter=_legacy_meter(text),
        key=_legacy_key(text),
        measures=[measure for measure in measures if measure],
    )
    if not example.has_notes:
        return None
    return example


def parse_music_body(raw: str) -> MusicExample | None:
    """Parse either a canonical token or legacy notation source."""
    text = (raw or "").strip()
    if not text:
        return None
    if MUSIC_TOKEN_PREFIX.lower() in text.lower():
        canonical = _parse_canonical(text)
        if canonical is not None:
            return canonical
    # Multi-staff plain LilyPond (``new Staff`` groups): parse the first
    # staff that yields notes instead of merging every staff into one.
    staff_starts = [
        m.start() for m in re.finditer(r"new\s+Staff", text, re.IGNORECASE)
    ]
    if staff_starts:
        for position, start in enumerate(staff_starts):
            end = (
                staff_starts[position + 1]
                if position + 1 < len(staff_starts) else len(text)
            )
            parsed = _parse_legacy(text[start:end])
            if parsed is not None and parsed.has_notes:
                return parsed
    return _parse_legacy(text)


def tokenize_music_body(raw: str) -> str:
    """Return a canonical token for ``raw`` if it contains readable notes."""
    example = parse_music_body(raw)
    if example is None or not example.has_notes:
        return ""
    return example_to_token(example)
