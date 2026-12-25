"""Read-only checks around a single Google Translate Documents PDF upload."""
from math import isfinite
from pathlib import Path
import re
import zlib

from . import documents, language
from .office import _PDF_GRAPHICS


_UNREADABLE = ("Scanned, mixed, blank or unreadable PDF page. Only text-only PDFs "
               "are supported; no OCR or layout reconstruction is performed.")


def _page_text(page, *, upload) -> list[str]:
    content = page.get_contents()
    if (content is None or len(content.get_data()) > 8 * 1024 * 1024 or page.rotation
            or page.get("/Annots") or "/AA" in page):
        raise ValueError(_UNREADABLE)
    text_started = background = False
    previous = None
    for args, op in content.operations:
        # BT can also start a font-selection-only block before the background.
        if op in (b"Tj", b"TJ", b"'", b'"'):
            text_started = True
        if not upload and op == b"Do" and not (text_started or background) and len(args) == 1:
            # Google can paint a single full-page raster *before* its actual
            # translated text layer. Never allow this exception for sources,
            # nested forms, overlays, or images without readable target text.
            obj = page["/Resources"]["/XObject"][args[0]]
            if (obj.get("/Subtype") == "/Image" and previous is not None
                    and previous == [page.mediabox.width, 0, 0, page.mediabox.height, 0, 0]):
                background = True
                continue
        previous = args if op == b"cm" else None
        if (op in _PDF_GRAPHICS
                or (op == b"Tr" and (len(args) != 1 or args[0] not in (0, 1, 2)))
                or (op in (b"Tm", b"cm") and (len(args) != 6 or args[1] or args[2]))):
            raise ValueError(_UNREADABLE)
    text = page.extract_text()
    if re.search(r"[\x00-\x08\x0e-\x1f\ue000-\uf8ff\ufffd]", text):
        raise ValueError(_UNREADABLE)
    rows = [row.strip() for row in text.splitlines() if any(c.isalpha() for c in row)]
    if not rows:
        raise ValueError(_UNREADABLE)
    return rows


def _read(path: Path, *, upload: bool):
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError

    try:
        size = path.stat().st_size
        if upload and size > 10_000_000:
            raise ValueError("PDF exceeds Google's 10 MB upload limit.")
        if not 0 < size <= 32 * 1024 * 1024:
            raise ValueError("Empty or oversized PDF.")
        with path.open("rb") as stream:
            stream.seek(max(0, size - 1024))
            if not stream.read().rstrip().endswith(b"%%EOF"):
                raise ValueError("Missing PDF end marker or unexpected trailing data.")
            stream.seek(0)
            reader = PdfReader(stream, strict=True)
            if reader.is_encrypted:
                raise ValueError("Encrypted PDF is unsupported.")
            root = reader.trailer["/Root"]
            if any(key in root for key in ("/AcroForm", "/OpenAction", "/AA", "/Names")):
                raise ValueError("Interactive PDFs and embedded content are unsupported.")
            count = root["/Pages"]["/Count"]
            if not 1 <= count <= 300:
                raise ValueError("Expected a PDF with 1 to 300 pages.")
            if root.get("/Type") != "/Catalog" or len(reader.pages) != count:
                raise ValueError("Invalid PDF page tree.")
            pages = []
            for page in reader.pages:
                dimensions = (float(page.mediabox.width), float(page.mediabox.height))
                if not all(isfinite(v) and v > 0 for v in dimensions):
                    raise ValueError("Invalid PDF page dimensions.")
                pages.append((dimensions, _page_text(page, upload=upload)))
            return pages
    except (PyPdfError, OSError, EOFError, KeyError, IndexError, TypeError, AttributeError,
            ArithmeticError, RecursionError, zlib.error) as exc:
        raise ValueError(f"Cannot read PDF: {exc}") from exc


def preflight(path: Path) -> list[str]:
    """Return detection units, never a reconstruction or a translation payload."""
    return [row for _, rows in _read(path, upload=True) for row in rows]


def validate(upload: Path, raw: Path, source: str, target: str) -> None:
    """Require a structurally comparable PDF with changed text on every page."""
    before, after = _read(upload, upload=True), _read(raw, upload=False)
    if len(before) != len(after):
        raise ValueError("Google changed the PDF page count.")
    script = language.target_script(target)
    for i, ((size, left), (result_size, right)) in enumerate(zip(before, after), 1):
        if any(abs(a - b) > 1 for a, b in zip(size, result_size)):
            raise ValueError(f"Google changed PDF page {i} dimensions.")
        documents._check_text(left, right, source, target)
        letters = "".join(c for row in right for c in row if c.isalpha())
        hits = len(script.findall(letters))
        if target == "ja":
            hits += len(language.target_script("zh-CN").findall(letters))
        if hits < len(letters) * .5:
            raise ValueError(f"Insufficient target-script text on PDF page {i}.")
    # A Latin-to-Latin change can otherwise pass with a single changed word.
    if language.target_script(source) == script:
        rows = [row for _, lines in after for row in lines]
        if sum(c.isalpha() for row in rows for c in row) >= 80:
            try:
                detected = language.vote(rows)
            except ValueError as exc:
                raise ValueError("Cannot verify the translated PDF language.") from exc
            if detected != target:
                raise ValueError(f"Expected PDF language {target}, detected {detected}.")
