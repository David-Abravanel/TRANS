"""One Google Documents submission. Never edit the words returned by Google."""
from collections import Counter
from hashlib import sha256
import re

from . import formats, language
from .model import read_text, write_text
from .subtitles import _parse


def inspect_source(path):
    ext = path.suffix[1:].lower()
    if ext not in ("txt", "srt") and path.stat().st_size > 10_000_000:
        raise ValueError("Document exceeds Google's 10 MB limit. No splitting or fallback.")
    if ext == "pdf":
        from .native_pdf import preflight
        return preflight(path)
    return formats.load(path, ext).units


def _check_text(before, after, source, target):
    # Check actual letters, not ZIP metadata, punctuation or a download event.
    def prose(rows):
        for line in rows:
            text = re.sub(r"<[^<>]*>|https?://\S+|www\.\S+", "", line)
            letters = "".join(ch for ch in text if ch.isalpha()).casefold()
            if letters:
                yield letters

    left, right = list(prose(before)), list(prose(after))
    if not right or "".join(left) == "".join(right):
        raise ValueError("Google returned unchanged or empty document text.")
    if sum(map(len, right)) < sum(map(len, left)) * .15:
        raise ValueError("Downloaded document appears truncated.")
    script = language.target_script(target)
    shared = language.target_script(source) == script
    # One unchanged name or identifier is fine. For long files look for
    # changes throughout the document, not just a translated first page.
    sections = 3 if len(left) >= 60 else 1
    for i in range(sections):
        a = left[i * len(left) // sections:(i + 1) * len(left) // sections]
        b = right[i * len(right) // sections:(i + 1) * len(right) // sections]
        hits = sum(bool(script.search(row)) for row in b)
        if (not hits or a == b or (len(a) >= 10 and hits < len(a) * .5)
                or (shared and len(a) >= 10 and len(a) == len(b)
                    and sum(x != y for x, y in zip(a, b)) < len(a) * .25)):
            raise ValueError(f"Insufficient translated content in document section {i+1}/{sections}.")


def _lines(text):
    return text.replace("\r\n", "\n").replace("\r", "\n").split("\n")


def _align_srt(before, rows, source, target):
    """Recover written-out IDs only at uniquely anchored source header positions."""
    if len(before) != len(rows):
        raise ValueError("Google changed the subtitle paragraph count.")
    if any(bool(a.strip()) != bool(b.strip()) for a, b in zip(before, rows)):
        raise ValueError("Google changed a subtitle separator or emptied a line.")
    # The source has already passed the strict SRT parser. A number in a
    # dialogue line is never an ID, even if it is the only word on that line.
    anchors = Counter(line.strip() for line in before if "-->" in line)
    script = language.target_script(target)
    repairs = []
    dialogue = []
    start = True
    cue = 0
    for i, line in enumerate(before):
        if not line.strip():
            start = True
            continue
        if start:
            start = False
            cue += 1
            timing = i if "-->" in line else i + 1
            if timing >= len(before) or "-->" not in before[timing] or rows[timing] != before[timing]:
                raise ValueError(f"Cue {cue}: timing or order changed.")
            if timing != i and rows[i] != line:
                label = rows[i].strip()
                if (anchors[before[timing].strip()] != 1 or not label[0].isalpha()
                        or not all(ch in " -־" or (ch.isalpha() and script.fullmatch(ch)) for ch in label)):
                    raise ValueError(f"Cue {cue}: changed or ambiguous SRT ID.")
                repairs.append(i)
        elif "-->" not in line:
            if "-->" in rows[i]:
                raise ValueError(f"Cue {cue}: unexpected timestamp in dialogue.")
            dialogue.append(i)
    # A translated ID is not evidence of translated dialogue.
    _check_text([before[i] for i in dialogue], [rows[i] for i in dialogue], source, target)
    for i in repairs:
        rows[i] = before[i]
    return len(repairs)


def deliver(path, candidate, source, target, get_site, ui):
    ext = path.suffix[1:].lower()
    wrapped = ext in ("srt", "txt")
    kind = "docx" if wrapped else ext
    upload = candidate.parent / ("source." + kind)
    raw = candidate if candidate.suffix.lower() == "." + kind else candidate.parent / "download.docx"
    with ui.stage("Preparing one document"):
        snapshot = path.read_bytes()
        original = sha256(snapshot).digest()
        if wrapped:
            from docx import Document
            text, codec = read_text(path)
            before = _lines(text)
            doc = Document()
            for line in before:
                doc.add_paragraph(line)
            doc.save(upload)
        else:
            # Upload a snapshot, not a live path that may change mid-request.
            upload.write_bytes(snapshot)
            if kind == "docx":
                before = formats.load(upload, "txt").units
        if upload.stat().st_size > 10_000_000:
            raise ValueError("Document exceeds Google's 10 MB limit. No splitting or fallback.")
    ui.debug(f"Sending one complete {kind.upper()} to Google Translate.")
    get_site().document(upload, raw, source, target, ui)
    with ui.stage("Verifying downloaded document"):
        if not raw.is_file() or not raw.stat().st_size:
            raise ValueError("Missing or empty Google download.")
        if raw.stat().st_size == upload.stat().st_size and raw.read_bytes() == upload.read_bytes():
            raise ValueError("Google returned the original document unchanged. No output published.")
        if kind == "docx":
            # The Office parser checks ZIP bounds and Word XML before we read text.
            after = formats.load(raw, "txt").units
            if ext != "srt" or raw == candidate:
                _check_text(before, after, source, target)
        elif kind in ("xlsx", "pptx"):
            from .native_office import validate
            validate(upload, raw, source, target)
        elif kind == "pdf":
            from .native_pdf import validate
            validate(upload, raw, source, target)
        else:
            raise ValueError(f"No document validator for .{kind}")
        if sha256(path.read_bytes()).digest() != original:
            raise ValueError("Source changed during translation. No output published.")
    if raw == candidate:
        return  # Publish the exact download, without reserializing Word XML.
    with ui.stage("Extracting subtitles" if ext == "srt" else "Extracting text"):
        result = Document(raw)
        rows = [p.text for p in result.paragraphs]
        if result.tables or len(rows) != len(before) or any("\n" in r or "\r" in r for r in rows):
            raise ValueError("Google changed the document paragraph structure.")
        if ext == "srt":
            recovered = _align_srt(before, rows, source, target)
            if recovered:
                ui.debug(f"Restored {recovered} original SRT IDs at matching timestamps.")
        elif any(a.strip() and not b.strip() for a, b in zip(before, rows)):
            raise ValueError("Google returned an empty paragraph for nonempty source text.")
        # Keep Google's dialogue verbatim, including any changes to tags.
        endings = re.findall(r"\r\n|\r|\n", text) + [""]
        output = "".join(row + ending for row, ending in zip(rows, endings, strict=True))
        write_text(candidate, output, codec)
    with ui.stage("Validating subtitles" if ext == "srt" else "Validating text"):
        saved, encoding = read_text(candidate)
        if encoding != codec or saved != output:
            raise ValueError("Saved text differs from the downloaded document.")
        if ext == "txt":
            return
        expected = _parse(text, "srt", "srt").cues
        actual = _parse(saved, "srt", "srt").cues
        if len(expected) != len(actual):
            raise ValueError(f"Expected {len(expected)} cues, received {len(actual)}.")
        for i, (a, b) in enumerate(zip(expected, actual), 1):
            if a != b:
                raise ValueError(f"Cue {i}: ID, timing, order or line count changed.")
        ui.subtitles = len(actual)
        ui.debug(f"Verified {len(actual)} subtitle cues; dialogue left as downloaded.")
