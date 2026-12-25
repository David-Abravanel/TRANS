"""Read-only verification of Google's original XLSX and PPTX downloads."""
from pathlib import Path
import re

from . import documents, office
from .model import protected_cell


_LINK = re.compile(r"(?:https?://|www\.)[^\s<>]+|[\w.+-]+@[\w.-]+\.\w+", re.I)
_RUN_PROPERTIES = {office._A + tag for tag in ("rPr", "defRPr", "endParaRPr")}


def _attributes(node, slides):
    # Google changes the proofing language (e.g. en-US -> iw), not the style.
    if slides and node.tag in _RUN_PROPERTIES:
        return {key: value for key, value in node.items() if key != "lang"}
    return node.attrib


def _check_run(left, right, name, slides):
    if not any(c.isalpha() for c in right):
        raise ValueError(f"Missing text in {name}.")
    if _LINK.findall(left) != _LINK.findall(right):
        raise ValueError(f"URL or email changed in {name}.")
    # Excel identifiers and structured table headers are already excluded by
    # _sheets. Uppercase slide headings, unlike stock codes, are often prose.
    if (slides and protected_cell(left) and not left.strip().isalpha()
            and left != right):
        raise ValueError(f"Identifier changed in {name}.")


def _compare_xml(name, original, downloaded, editable, slides):
    """Compare the ordered XML trees, including run boundaries and all references."""
    message = f"Office structure, style or protected value changed in {name}."
    for left, right in zip(original.iter(), downloaded.iter(), strict=True):
        if (left.tag != right.tag or len(left) != len(right)
                or _attributes(left, slides) != _attributes(right, slides)
                or (left.tail or "").strip() != (right.tail or "").strip()):
            raise ValueError(message)
        if left in editable:
            before, after = left.text, right.text or ""
            _check_run(before, after, name, slides)
            yield before, after
        elif left.text != right.text:
            # Insignificant indentation around child elements may differ.
            if len(left) and not (left.text or "").strip() and not (right.text or "").strip():
                continue
            if left.tag == office._X + "f":
                raise ValueError(f"Formula changed in {name}.")
            raise ValueError(message)


def validate(upload: Path, raw: Path, source: str, target: str) -> None:
    """Accept only structural matches with evidence of translated slide/cell text."""
    ext = upload.suffix.lower()
    if ext not in {".xlsx", ".pptx"} or ext != raw.suffix.lower():
        raise ValueError("Expected matching XLSX or PPTX documents.")
    slides = ext == ".pptx"
    try:
        # Reuse the bounded Office reader and its *source* text selection.
        # Never use a downloaded file to decide which nodes may change.
        package = office._Package(upload)
        if slides:
            office._slides(package)
        else:
            office._sheets(package)
        editable = {node for node, field, _, _ in package.edits if field == "text"}
        _, parts, _ = office._unpack(raw)
        if parts.keys() != package.parts.keys():
            raise ValueError("Office package parts were added or removed.")
        before, after = [], []
        for name, data in package.parts.items():
            result = parts[name]
            if name not in package.changed and result == data:
                continue
            if not name.endswith((".xml", ".rels")):
                raise ValueError(f"Office object changed in {name}.")
            original = (package.changed[name].getroot() if name in package.changed
                        else office._xml(data, name))
            downloaded = office._xml(result, name)
            # Notes and comments are checked for damage, but cannot by
            # themselves prove translation of the visible document.
            visible = name.startswith(("ppt/slides/", "xl/worksheets/", "xl/sharedStrings."))
            for a, b in _compare_xml(name, original, downloaded, editable, slides):
                if visible and (not protected_cell(a) or (slides and a.strip().isalpha())):
                    before.append(a)
                    after.append(b)
        documents._check_text(before, after, source, target)
    except (OSError, IndexError, KeyError, TypeError, OverflowError) as exc:
        raise ValueError(f"Cannot verify {ext} document: {exc}") from exc
