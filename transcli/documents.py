"""One Google Documents submission. Never edit the words returned by Google."""
from collections import Counter
from hashlib import sha256
import re
import unicodedata

from . import formats, language
from .model import read_text, write_text
from .subtitles import NonNumericCueID, _parse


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


def _recover_srt_ids(before, rows):
    """Called only after a nonnumeric ID in the download, never on normal input."""
    if len(before) != len(rows):
        raise ValueError("Google changed the subtitle paragraph count.")
    if any(bool(a.strip()) != bool(b.strip()) for a, b in zip(before, rows)):
        raise ValueError("Google changed a subtitle separator or emptied a line.")
    # The source passed the strict parser: only a timing line may contain
    # "-->", and only an ID or a blank may immediately precede that line.
    timings = [i for i, line in enumerate(before) if "-->" in line]
    anchors = Counter(tuple(before[i].split()[:3]) for i in timings)
    fixed = rows.copy()
    count = 0
    for cue, i in enumerate(timings, 1):
        if rows[i] != before[i]:
            raise ValueError(f"Cue {cue}: timing or order changed.")
        if not i or not before[i-1].strip() or rows[i-1] == before[i-1]:
            continue
        label = rows[i-1].strip()
        # Unicode letters, combining marks, separators and word punctuation.
        # A conflicting number, mixed identifier or markup is not a word label.
        words = any(c.isalpha() for c in label) and all(
            c.isalpha() or unicodedata.category(c) in {"Mn", "Mc", "Pd", "Zs", "Cf"}
            or c in "'’" for c in label)
        if not words or anchors[tuple(before[i].split()[:3])] != 1:
            raise ValueError(f"Cue {cue}: changed or ambiguous SRT ID.")
        fixed[i-1] = before[i-1]
        count += 1
    return fixed, count


def _validate_srt(text, before, rows, endings, source, target, ui):
    expected = _parse(text, "srt", "srt")
    output = "".join(row + end for row, end in zip(rows, endings, strict=True))
    try:
        actual = _parse(output, "srt", "srt")
    except NonNumericCueID:
        fixed, count = _recover_srt_ids(before, rows)
        output = "".join(row + end for row, end in zip(fixed, endings, strict=True))
        actual = _parse(output, "srt", "srt")
        ui.debug(f"Restored {count} original SRT IDs at matching timestamps.")
    if len(expected.cues) != len(actual.cues):
        raise ValueError(f"Expected {len(expected.cues)} cues, received {len(actual.cues)}.")
    for i, (a, b) in enumerate(zip(expected.cues, actual.cues), 1):
        if a != b:
            raise ValueError(f"Cue {i}: ID, timing, order or line count changed.")
    # IDs and timestamps are never evidence of translated content.
    _check_text(expected.units, actual.units, source, target)
    ui.subtitles = len(actual.cues)
    return output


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
        if any(a.strip() and not b.strip() for a, b in zip(before, rows)):
            raise ValueError("Google returned an empty paragraph for nonempty source text.")
        # Keep Google's dialogue verbatim, including any changes to tags.
        endings = re.findall(r"\r\n|\r|\n", text) + [""]
    with ui.stage("Validating subtitles" if ext == "srt" else "Validating text"):
        if ext == "srt":
            output = _validate_srt(text, before, rows, endings, source, target, ui)
        else:
            output = "".join(row + ending for row, ending in zip(rows, endings, strict=True))
        write_text(candidate, output, codec)
        saved, encoding = read_text(candidate)
        if encoding != codec or saved != output:
            raise ValueError("Saved text differs from the downloaded document.")
        if ext == "srt":
            ui.debug(f"Verified {ui.subtitles} subtitle cues; dialogue left as downloaded.")
