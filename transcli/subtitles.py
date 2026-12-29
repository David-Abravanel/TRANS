"""Translate dialogue in place, without normalizing the surrounding subtitle file."""
import re
from itertools import groupby
from pathlib import Path

from .model import Document, read_text, write_text


_BLOCK_FORMATS = {"srt", "vtt", "sbv"}
_FORMATS = _BLOCK_FORMATS | {"ass", "ssa", "sub", "lrc"}
_CLOCKS = {
    "srt": r"[0-9]{2,}:[0-5][0-9]:[0-5][0-9],[0-9]{3}",
    "vtt": r"(?:[0-9]{2,}:)?[0-5][0-9]:[0-5][0-9]\.[0-9]{3}",
    "sbv": r"[0-9]+:[0-5][0-9]:[0-5][0-9]\.[0-9]{3}",
    "ass": r"[0-9]+:[0-5][0-9]:[0-5][0-9]\.[0-9]{2}",
}
_LRC_TIME = r"[0-9]+:[0-5][0-9](?:[.:][0-9]{1,3})?"
_LRC_PREFIX = re.compile(rf"(?:\[{_LRC_TIME}\][ \t]*)+")
_DIRECTION = "\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
_MARKUP = re.compile(
    r"""<(?:[^<>"']|"[^"]*"|'[^']*')*>|<[^<>]*>|\{[^{}]*\}"""
    r"|\\[Nnh]|&(?:#\d+|#x[\da-fA-F]+|[a-zA-Z]\w*);"
    rf"|\[{_LRC_TIME}\]|\[/?(?i:br|b|i|u|s|color|font|size)(?:=[^\]]*)?\]"
)
_LEAD = re.compile(rf"[\s{_DIRECTION}]*(?:(?:[-–—♪♫]|>>)\s*)*")
_BRACKET = re.compile(r"\[[^\]]{1,60}\](?:\s*[:：]\s*|[ \t]+)")
_LABEL = re.compile(r"([^\W\d_][^\W\d_.'’\-]*(?:[.'’\-][^\W\d_]+)*)[ \t]*[:：](?=[ \t]|$)[ \t]*")


def _prefix(text, fmt):
    lead = _LEAD.match(text)[0]
    # WebVTT voices and ASS/SSA Name fields are already outside the dialogue.
    if fmt in {"vtt", "ass", "ssa"}:
        return lead
    rest = text[len(lead):]
    bracket = _BRACKET.match(rest)
    if bracket:
        return lead + bracket[0]
    label = _LABEL.match(rest)
    if label:
        name = label[1]
        marked = any(c in lead for c in "-–—>" + _DIRECTION)
        if (fmt == "lrc" and name in {"F", "M", "Duet"}) or (
                fmt in {"srt", "sbv", "sub"} and (name.isupper() or marked)):
            return lead + label[0]
    return lead


class _Template:
    """String parts are immutable file content; integers point into units."""

    def __init__(self, fmt: str, target: str):
        self.fmt = fmt
        self.converting = fmt != target
        self.parts: list[str | int] = []
        self.units: list[str] = []
        self.cues = []

    def render(self, values: list[str]) -> str:
        if len(values) != len(self.units):
            raise ValueError("Wrong number of subtitle translations")
        for value in values:
            if (not value.strip() or value.splitlines() != [value] or "\0" in value
                    or _MARKUP.search(value) or (self.fmt == "sub" and "|" in value)):
                raise ValueError("Expected single-line dialogue without subtitle markup")
        return "".join(p if isinstance(p, str) else values[p] for p in self.parts)

    def dialogue(self, line: str):
        # Keep hard breaks, inline formatting, karaoke timing and ASS vector
        # drawings out of translation.
        drawing = False
        at_start = True
        pos = 0
        for match in _MARKUP.finditer(line):
            at_start = self._plain(line[pos:match.start()], at_start, drawing)
            tag = match.group()
            if self.converting and not re.fullmatch(r"</?[biu]>|&(?:amp|lt|gt|nbsp|lrm|rlm);", tag):
                raise ValueError(f"Cannot convert subtitle markup losslessly: {tag}")
            self.parts.append(tag)
            if self.fmt in {"ass", "ssa"} and tag.startswith("{"):
                for mode in re.finditer(r"\\(?:p([0-9]+)|r)", tag):
                    drawing = int(mode[1] or "0") != 0
            if tag in (r"\N", r"\n") or tag.lower() == "[br]":
                at_start = True
            pos = match.end()
        self._plain(line[pos:], at_start, drawing)

    def _plain(self, text: str, at_start: bool, drawing: bool) -> bool:
        if drawing:
            self.parts.append(text)
            return at_start
        if re.search(r"</?[a-zA-Z!]|[{}]", text):
            raise ValueError("Incomplete or nested subtitle markup")
        if at_start:
            prefix = _prefix(text, self.fmt)
            self.parts.append(prefix)
            text = text[len(prefix):]
        content = text.strip().strip(_DIRECTION + "♪♫").strip()
        if not any(c.isalnum() for c in content):
            self.parts.append(text)
            return at_start
        start = text.index(content)
        self.parts.extend((text[:start], len(self.units), text[start + len(content):]))
        self.units.append(content)
        return False


def _interval(start: str, end: str):
    def ticks(time):
        fields = [int(n) for n in re.split(r"[:,.]", time)]
        h, m, s, fraction = ([0] + fields)[-4:]
        return h, m, s, fraction

    if ticks(end) <= ticks(start):
        raise ValueError(f"Subtitle end must follow start: {start} - {end}")


def _timing(line: str, fmt: str, target: str) -> str:
    clock = _CLOCKS[fmt]
    sep = r"[ \t]*,[ \t]*" if fmt == "sbv" else r"[ \t]+-->[ \t]+"
    settings = {
        "srt": r"(?:\s+X1:\d+\s+X2:\d+\s+Y1:\d+\s+Y2:\d+)?",
        "vtt": r"(?:[ \t]+(?:vertical|line|position|size|align|region):\S+)*",
        "sbv": "",
    }[fmt]
    match = re.fullmatch(rf"[ \t]*({clock}){sep}({clock})({settings})\s*", line)
    if not match or line.count("-->") > 1:
        raise ValueError(f"Invalid {fmt} timing: {line.strip()}")
    start, end, extra = match.groups()
    _interval(start, end)
    if fmt == target:
        return line
    if extra:
        raise ValueError("Cue positioning cannot be converted losslessly")

    def convert(stamp):
        if target == "vtt":
            return stamp.replace(",", ".")
        return ("00:" if stamp.count(":") == 1 else "") + stamp.replace(".", ",")

    return f"{convert(start)} --> {convert(end)}" + line[len(line.rstrip("\r\n")):]


class NonNumericCueID(ValueError):
    """Only this parse failure can indicate a translated SRT identifier."""


def _blocks(doc: _Template, lines: list[str], target: str):
    fmt = doc.fmt
    newline = lines[0][len(lines[0].rstrip("\r\n")):] or "\n"
    if doc.converting and target == "vtt":
        doc.parts.append("WEBVTT" + newline * 2)
    groups = groupby(lines, key=lambda s: not s.strip())
    if fmt == "vtt":
        header = list(next(groups)[1])
        if (not re.fullmatch(r"WEBVTT(?:[ \t].*)?", header[0].rstrip("\r\n"))
                or any("-->" in line for line in header)):
            raise ValueError("Invalid WEBVTT header or missing blank line")
        if doc.converting:
            if len(header) != 1 or header[0].strip() != "WEBVTT":
                raise ValueError("Cannot preserve WebVTT header metadata in SRT")
            next(groups, None)  # header separator
        else:
            doc.parts.extend(header)

    count = 0
    for blank, group in groups:
        if blank:
            doc.parts.extend(group)
            continue
        block = list(group)
        first = block[0].strip()
        if fmt == "vtt" and (re.match(r"NOTE(?:\s|$)", first) or first in {"STYLE", "REGION"}):
            if (count and first in {"STYLE", "REGION"}) or any("-->" in s for s in block):
                raise ValueError("Invalid WebVTT metadata block")
            if doc.converting:
                raise ValueError("Cannot preserve WebVTT notes, styles or regions in SRT")
            doc.parts.extend(block)
            continue
        if fmt == "sbv" and not count:
            while block and re.match(r"^\[(?:INFORMATION|END INFORMATION|SUBTITLE|TITLE|"
                                     r"AUTHOR|SOURCE|PRG|FILEPATH|COLF|STYLE|FONT|SIZE)\]", block[0], re.I):
                doc.parts.append(block.pop(0))
            if not block:
                continue

        count += 1
        identifier = None
        if fmt != "sbv" and "-->" not in first:
            if (fmt == "srt" or target == "srt") and not re.fullmatch(r"[0-9]+", first):
                raise NonNumericCueID(f"Not a numeric SRT cue ID: {first}")
            identifier = block.pop(0)
            doc.parts.append(identifier)
        elif doc.converting and target == "srt":
            identifier = f"{count}{newline}"
            doc.parts.append(identifier)
        if len(block) < 2:
            raise ValueError(f"Missing subtitle timing or dialogue in cue {count}")
        timing = _timing(block[0], fmt, target)
        doc.cues.append((identifier, timing, len(block) - 1))
        doc.parts.append(timing)
        for line in block[1:]:
            if "-->" in line or (fmt == "sbv" and re.match(rf"\s*{_CLOCKS['sbv']}\s*,", line)):
                raise ValueError("Missing blank line between subtitle cues")
            doc.dialogue(line)


def _ass(doc: _Template, lines: list[str]):
    events = False
    fields = None
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            events = stripped.lower() == "[events]"
            fields = None
        key, _, data = line.partition(":")
        key = key.strip().lower()
        if key == "scripttype":
            dialect = {"v4.00": "ssa", "v4.00+": "ass"}.get(data.strip().lower())
            if dialect and dialect != doc.fmt:
                raise ValueError("ScriptType does not match the subtitle extension")
        if events and key == "format":
            fields = [f.strip().lower() for f in data.split(",")]
            if (fields[-1] != "text" or not {"start", "end"} <= set(fields)
                    or len(set(fields)) != len(fields)):
                raise ValueError("Invalid ASS/SSA Events Format; Text must be last")
        if events and key == "dialogue":
            if not fields:
                raise ValueError("Missing ASS/SSA Events Format")
            values = data.split(",", len(fields) - 1)
            if len(values) != len(fields):
                raise ValueError("Incomplete ASS/SSA Dialogue")
            start, end = (values[fields.index(f)].strip() for f in ("start", "end"))
            if not all(re.fullmatch(_CLOCKS["ass"], t) for t in (start, end)):
                raise ValueError("Invalid ASS/SSA timestamp")
            _interval(start, end)
            doc.parts.append(line[:len(line) - len(values[-1])])
            doc.dialogue(values[-1])
        else:
            if events and re.match(r"(?i)dialogue\b", stripped):
                raise ValueError("Malformed ASS/SSA Dialogue")
            doc.parts.append(line)


def _line_based(doc: _Template, lines: list[str]):
    for line in lines:
        if not line.strip():
            doc.parts.append(line)
            continue
        if doc.fmt == "sub":
            match = re.match(r"\s*\{([0-9]+)\}\{([0-9]+)\}", line)
            if not match:
                raise ValueError("Only MicroDVD frame-based .sub files are supported")
            start, end = map(int, match.groups())
            body = line[match.end():]
            if start == end and start in (0, 1) and re.fullmatch(r"\s*\d+(?:[.,]\d+)?\s*", body):
                doc.parts.append(line)
                continue
            if end <= start or not body.strip():
                raise ValueError("Invalid MicroDVD cue")
            doc.parts.append(match[0])
            for i, fragment in enumerate(body.split("|")):
                if i:
                    doc.parts.append("|")
                doc.dialogue(fragment)
        else:
            if re.fullmatch(r"\s*\[[a-zA-Z][\w -]*:[^\]]*\]\s*", line):
                doc.parts.append(line)
                continue
            match = _LRC_PREFIX.match(line.lstrip())
            if not match:
                raise ValueError("Expected a timestamp or metadata on each LRC line")
            offset = len(line) - len(line.lstrip()) + match.end()
            if re.search(rf"[\[<](?!{_LRC_TIME}[\]>])\d+:", line[offset:]):
                raise ValueError("Invalid additional LRC timestamp")
            doc.parts.append(line[:offset])
            doc.dialogue(line[offset:])


def _parse(text: str, fmt: str, target: str) -> _Template:
    if not text.strip() or "\0" in text:
        raise ValueError("Empty or binary subtitle file")
    doc = _Template(fmt, target)
    lines = text.splitlines(keepends=True)
    if fmt in _BLOCK_FORMATS:
        _blocks(doc, lines, target)
    elif fmt in {"ssa", "ass"}:
        _ass(doc, lines)
    else:
        _line_based(doc, lines)
    if not doc.units:
        raise ValueError("No translatable subtitle dialogue found")
    return doc


def load(path: Path, target_format: str) -> Document:
    fmt = path.suffix.lower().lstrip(".")
    if fmt not in _FORMATS or (fmt != target_format and {fmt, target_format} != {"srt", "vtt"}):
        raise ValueError(f"Unsupported subtitle conversion: {fmt} -> {target_format}")
    text, codec = read_text(path)
    template = _parse(text, fmt, target_format)
    if fmt == "srt" and target_format == "vtt" and codec.startswith("utf-16"):
        codec = "utf-8"  # WebVTT requires UTF-8.

    def write(values: list[str], output: Path):
        write_text(output, template.render(values), codec)

    def validate(values: list[str], output: Path):
        actual, encoding = read_text(output)
        reopened = _parse(actual, target_format, target_format)
        if len(reopened.cues) != len(template.cues):
            raise ValueError(f"Expected {len(template.cues)} cues, received {len(reopened.cues)}.")
        for index, (expected, found) in enumerate(zip(template.cues, reopened.cues), 1):
            if expected != found:
                raise ValueError(f"Cue {index}: ID, order, timing or dialogue line count changed.")
        if encoding != codec or actual != template.render(values):
            raise ValueError("Subtitle output differs from the expected text, metadata or encoding")

    return Document(template.units, write, validate)
