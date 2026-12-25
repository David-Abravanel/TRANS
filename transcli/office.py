"""Local, run-preserving package translation and conservative plain text export."""
from __future__ import annotations

import posixpath
import re
import zipfile
import zlib
from copy import copy
from io import BytesIO
from pathlib import Path
from urllib.parse import unquote, urlsplit

from lxml import etree as ET

from .model import Document, protected_cell

_MB = 1024 * 1024
_OO = "http://schemas.openxmlformats.org/"
_W = "{" + _OO + "wordprocessingml/2006/main}"
_A = "{" + _OO + "drawingml/2006/main}"
_P = "{" + _OO + "presentationml/2006/main}"
_X = "{" + _OO + "spreadsheetml/2006/main}"
_R = "{" + _OO + "officeDocument/2006/relationships}"
_REL = "{" + _OO + "package/2006/relationships}"
_OD = "{urn:oasis:names:tc:opendocument:xmlns:"
_O, _T, _B = (_OD + name + ":1.0}" for name in ("office", "text", "table"))
_OD_TYPES = {"odt": "text", "odp": "presentation", "ods": "spreadsheet"}
_HTML = "{http://www.w3.org/1999/xhtml}"
_OPF = "{http://www.idpf.org/2007/opf}"
_BREAK = re.compile(r"([\r\n\v\f\x1c-\x1e\x85\u2028\u2029\t]+)")


def _check(ok, message):
    if not ok:
        raise ValueError(message)


def _template(value: str, units: list[str]) -> list[str | int]:
    """Keep separators, margins and nonlinguistic lines outside translation."""
    pieces = []
    for line in _BREAK.split(value):
        core = line.strip()
        if not any(c.isalpha() for c in core):
            pieces.append(line)
            continue
        start = line.index(core)
        pieces.extend((line[:start], len(units), line[start + len(core):]))
        units.append(core)
    return pieces


def _fill(template, translations):
    return "".join(translations[p] if isinstance(p, int) else p for p in template)


def _check_lines(units, translations):
    _check(len(units) == len(translations) and all(
        isinstance(t, str) and t.strip() and not _BREAK.search(t) and "\0" not in t
        for t in translations
    ), "Expected one nonempty translated line per original unit.")


def _plain(text: str) -> Document:
    units = []
    template = _template(text, units)
    _check(units, "No translatable text found.")

    def render(translations):
        _check_lines(units, translations)
        return _fill(template, translations).encode("utf-8")

    def validate(translations, path):
        _check(path.read_bytes() == render(translations), "Text export validation failed.")

    return Document(units, lambda ts, p: p.write_bytes(render(ts)), validate)


def _xml(data: bytes, name: str):
    _check(len(data) <= 16 * _MB, f"XML part too large: {name}")
    parser = ET.XMLParser(resolve_entities=False, load_dtd=False, no_network=True,
                          huge_tree=False, recover=False, strip_cdata=False)
    try:
        root = ET.fromstring(data, parser)
    except ET.XMLSyntaxError as exc:
        raise ValueError(f"Invalid XML in {name}: {exc}") from exc
    info = root.getroottree().docinfo
    if info.doctype:
        _check(info.doctype == "<!DOCTYPE html>" and root.tag == _HTML + "html"
               and not info.internalDTD.entities() and not info.internalDTD.elements(),
               f"Unsupported XML DTD or entity in {name}")
    return root


def _unpack(path: Path):
    _check(path.stat().st_size <= 128 * _MB, "Document archive too large.")
    try:
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
            _check(len(infos) <= 4096 and sum(i.file_size for i in infos) <= 128 * _MB,
                   "Too many entries or too much expanded archive data.")
            seen, parts = set(), {}
            for i in infos:
                name = i.filename
                key = name.casefold()
                _check(name and name == i.orig_filename and key not in seen
                       and "\\" not in name and ":" not in name
                       and not {"", ".", ".."}.intersection(name.removesuffix("/").split("/"))
                       and (i.external_attr >> 16) & 0o170000 != 0o120000,
                       f"Unsafe or duplicate archive path: {name}")
                seen.add(key)
                _check(not i.flag_bits & 1 and i.compress_type in (0, 8)
                       and i.file_size <= 32 * _MB
                       and i.file_size <= max(_MB, i.compress_size * 300),
                       f"Encrypted, unsupported or oversized archive entry: {name}")
                _check(not key.startswith("_xmlsignatures/") and not key.endswith(
                    ("vbaproject.bin", "signatures.xml", "encryption.xml")),
                    "Signed, encrypted or macro-enabled packages are unsupported.")
                parts[name] = archive.read(i)
            return infos, parts, archive.comment
    except (zipfile.BadZipFile, NotImplementedError, EOFError, zlib.error) as exc:
        raise ValueError(f"Invalid or unsupported ZIP package: {exc}") from exc


class _Package:
    def __init__(self, path):
        self.infos, self.parts, self.comment = _unpack(path)
        self.units = []
        self.edits = []
        self.changed = {}

    def part(self, name, tag):
        _check(name in self.parts, f"Missing package part: {name}")
        root = _xml(self.parts[name], name)
        _check(root.tag == tag, f"Unexpected document type in {name}")
        return root

    def add(self, name, node, field="text", mirror=None):
        value = getattr(node, field)
        if not value:
            return
        before = len(self.units)
        template = _template(value, self.units)
        if len(self.units) != before:
            self.changed[name] = node.getroottree()
            self.edits.append((node, field, template, mirror))

    def render(self, translations):
        _check_lines(self.units, translations)
        for node, field, template, mirror in self.edits:
            value = _fill(template, translations)
            setattr(node, field, value)
            if mirror is not None:
                mirror.set(_O + "string-value", value)
        parts = self.parts.copy()
        for name, tree in self.changed.items():
            parts[name] = ET.tostring(tree, encoding="UTF-8", xml_declaration=True,
                                      standalone=tree.docinfo.standalone)
        return parts

    def write(self, translations, path):
        parts = self.render(translations)
        with zipfile.ZipFile(path, "w") as archive:
            archive.comment = self.comment
            for info in self.infos:
                archive.writestr(copy(info), parts[info.filename])

    def validate(self, translations, path):
        infos, parts, comment = _unpack(path)
        _check(comment == self.comment and list(parts) == list(self.parts)
               and [i.compress_type for i in infos] == [i.compress_type for i in self.infos]
               and parts == self.render(translations), "Output package validation failed.")
        for name in self.changed:
            _xml(parts[name], name)


def _office_root(pkg, name, tag):
    types = pkg.part("[Content_Types].xml", "{" + _OO + "package/2006/content-types}Types")
    rels = pkg.part("_rels/.rels", _REL + "Relationships")
    _check(any(r.get("Type", "").endswith("/officeDocument")
               and r.get("Target", "").lstrip("/") == name for r in rels)
           and any(t.get("PartName") == "/" + name
                   and t.get("ContentType", "").endswith(".main+xml") for t in types),
           "Unsupported Office package structure.")
    return pkg.part(name, tag)


def _word(pkg, as_text):
    main = "word/document.xml"
    root = _office_root(pkg, main, _W + "document")
    body = root.find(_W + "body")
    _check(body is not None, "Missing Word document body.")
    if as_text:
        strings = []
        for event, el in ET.iterwalk(body, events=("start", "end")):
            if event == "start":
                if el.tag == _W + "t":
                    strings.append(el.text or "")
                elif el.tag in (_W + "br", _W + "cr"):
                    strings.append("\n")
                elif el.tag == _W + "tab":
                    strings.append("\t")
            elif el.tag == _W + "p":
                strings.append("\n")
        return _plain("".join(strings))

    stories = {main: body}
    for name in pkg.parts:
        match = re.fullmatch(r"word/(header|footer|footnotes|endnotes|comments)\d*\.xml", name)
        if match:
            kind = match[1]
            stories[name] = pkg.part(name, _W + {"header": "hdr", "footer": "ftr"}.get(kind, kind))
    for name, story in stories.items():
        # Never rewrite field instructions or cached results, e.g. cross-references.
        depth = 0
        for el in story.iter(_W + "fldChar", _W + "t", _A + "t"):
            if el.tag == _W + "fldChar":
                kind = el.get(_W + "fldCharType")
                depth += (kind == "begin") - (kind == "end")
                _check(depth >= 0, "Unbalanced Word fields.")
            elif not depth and next(el.iterancestors(
                    _W + "fldSimple", _W + "del", _W + "moveFrom"), None) is None:
                pkg.add(name, el)
        _check(depth == 0, "Unbalanced Word fields.")


def _slides(pkg):
    _office_root(pkg, "ppt/presentation.xml", _P + "presentation")
    for name in pkg.parts:
        match = re.fullmatch(r"ppt/(?:slides/slide|notesSlides/notesSlide|comments/comment)\d+\.xml", name)
        if not match:
            continue
        kind = {"slides": "sld", "notesSlides": "notes", "comments": "cmLst"}[name.split("/")[1]]
        root = pkg.part(name, _P + kind)
        for el in root.iter(_A + "t", _P + "text"):
            if el.getparent().tag != _A + "fld":
                pkg.add(name, el)


def _target(base, href):
    url = urlsplit(href)
    _check(not url.scheme and not url.netloc and url.path, "Expected local document reference.")
    return posixpath.normpath(posixpath.join(posixpath.dirname(base),
                                            unquote(url.path))).lstrip("/")


def _headers(pkg, name, sheet):
    # Table headers double as column identifiers in Excel structured references.
    headers = set()
    tables = sheet.findall(f"{_X}tableParts/{_X}tablePart")
    if tables:
        rels = pkg.part("xl/worksheets/_rels/" + posixpath.basename(name) + ".rels",
                        _REL + "Relationships")
        links = {r.get("Id"): r.get("Target") for r in rels}
        from openpyxl.utils.cell import range_boundaries, get_column_letter
        for part in tables:
            table = pkg.part(_target(name, links.get(part.get(_R + "id"), "")), _X + "table")
            if table.get("headerRowCount") != "0":
                left, row, right, _ = range_boundaries(table.get("ref", ""))
                _check(left and right and row and right <= 16384, "Invalid Excel table range.")
                headers.update(get_column_letter(col) + str(row) for col in range(left, right + 1))
    return headers


def _sheets(pkg):
    _office_root(pkg, "xl/workbook.xml", _X + "workbook")
    shared_name = "xl/sharedStrings.xml"
    shared = (pkg.part(shared_name, _X + "sst").findall(_X + "si")
              if shared_name in pkg.parts else [])
    used, protected = set(), set()

    def rich_text(name, root):
        if root.tag != _X + "comments" and protected_cell(
                "".join(t.text or "" for t in root.iter(_X + "t"))):
            return
        for el in root.iter(_X + "t"):
            if el.getparent().tag in (_X + "r", _X + "is", _X + "si", _X + "text"):
                pkg.add(name, el)

    for name in pkg.parts:
        if re.fullmatch(r"xl/comments(?:/comment)?\d+\.xml", name):
            rich_text(name, pkg.part(name, _X + "comments"))
        if not re.fullmatch(r"xl/worksheets/sheet\d+\.xml", name):
            continue
        sheet = pkg.part(name, _X + "worksheet")
        headers = _headers(pkg, name, sheet)
        for cell in sheet.iter(_X + "c"):
            skip = cell.find(_X + "f") is not None or cell.get("r") in headers
            if cell.get("t") == "s":
                index = int(cell.findtext(_X + "v", "-1"))
                _check(0 <= index < len(shared), "Invalid shared string index.")
                (protected if skip else used).add(index)
            elif not skip and cell.get("t") == "inlineStr":
                rich_text(name, cell)
    for index in sorted(used - protected):
        rich_text(shared_name, shared[index])


def _mixed(pkg, name, node, allowed, mirror=None):
    if not allowed(node):
        return
    pkg.add(name, node, mirror=mirror)
    for child in node:
        _mixed(pkg, name, child, allowed)
        pkg.add(name, child, "tail")


def _odf(pkg, fmt):
    kind = _OD_TYPES[fmt]
    _check(pkg.parts.get("mimetype") == b"application/vnd.oasis.opendocument." + kind.encode(),
           "Incorrect OpenDocument MIME type.")
    manifest = pkg.part("META-INF/manifest.xml", _OD + "manifest:1.0}manifest")
    _check(manifest.find(".//" + _OD + "manifest:1.0}encryption-data") is None,
           "Encrypted OpenDocument files are unsupported.")
    content = pkg.part("content.xml", _O + "document-content")
    body = content.find(_O + "body/" + _O + kind)
    _check(body is not None, "Missing OpenDocument body.")
    roots = {"content.xml": body}
    if "styles.xml" in pkg.parts:
        roots["styles.xml"] = pkg.part("styles.xml", _O + "document-styles")
    for name, root in roots.items():
        for p in root.iter(_T + "p", _T + "h"):
            cell = next(p.iterancestors(_B + "table-cell", _B + "covered-table-cell"), None)
            mirror = None
            if cell is not None:
                if (cell.tag == _B + "covered-table-cell" or _B + "formula" in cell.attrib
                        or cell.get(_O + "value-type", "string") != "string"
                        or protected_cell("".join(p.itertext()))):
                    continue
                if _O + "string-value" in cell.attrib:
                    _check(len(cell) == 1 and len(p) == 0 and cell.get(_O + "string-value") == p.text,
                           "Cannot safely synchronize rich OpenDocument string values.")
                    mirror = cell
            _mixed(pkg, name, p, lambda e: e.tag in (
                _T + "p", _T + "h", _T + "span", _T + "a", _T + "ruby-base"), mirror)


def _epub(pkg):
    _check(pkg.parts.get("mimetype") == b"application/epub+zip", "Incorrect EPUB MIME type.")
    ns = "{urn:oasis:names:tc:opendocument:xmlns:container}"
    container = pkg.part("META-INF/container.xml", ns + "container")
    files = container.findall(ns + "rootfiles/" + ns + "rootfile")
    _check(len(files) == 1, "Only single-rendition EPUB is supported.")
    base = files[0].get("full-path")
    opf = pkg.part(base, _OPF + "package")
    _check(not any(e.get("property") == "rendition:layout" and e.text == "pre-paginated"
                   for e in opf.iter(_OPF + "meta")), "Fixed-layout EPUB is unsupported.")
    items = opf.findall(_OPF + "manifest/" + _OPF + "item")
    xhtml = {e.get("id"): _target(base, e.get("href", "")) for e in items
             if e.get("media-type") == "application/xhtml+xml"}
    spine = opf.findall(_OPF + "spine/" + _OPF + "itemref")
    _check(spine and all(e.get("idref") in xhtml and "rendition:layout-pre-paginated"
                         not in e.get("properties", "") for e in spine),
           "Unsupported EPUB spine or fixed layout.")
    skip = {_HTML + tag for tag in ("script", "style", "code", "pre", "kbd", "samp", "var")}

    def allowed(e):
        return (isinstance(e.tag, str) and e.tag.startswith(_HTML) and e.tag not in skip
                and e.get("translate", "").lower() != "no" and "hidden" not in e.attrib)

    for name in dict.fromkeys(xhtml.values()):
        page = pkg.part(name, _HTML + "html")
        body = page.find(_HTML + "body")
        _check(body is not None, f"Missing XHTML body in {name}")
        if allowed(page):
            _mixed(pkg, name, body, allowed)
    ncx = "{http://www.daisy.org/z3986/2005/ncx/}"
    for item in items:
        if item.get("media-type") == "application/x-dtbncx+xml":
            name = _target(base, item.get("href", ""))
            for label in pkg.part(name, ncx + "ncx").iter(ncx + "text"):
                pkg.add(name, label)


_PDF_ERROR = ("Scanned, mixed or unreadable PDF: OCR or layout analysis is required. "
              "Only text-only PDFs can be exported with --format txt.")
_PDF_GRAPHICS = {b"Do", b"INLINE IMAGE", b"sh", b"S", b"s", b"f", b"F", b"f*",
                 b"B", b"B*", b"b", b"b*"}


def _pdf(path):
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError

    _check(path.stat().st_size <= 32 * _MB, "PDF too large.")
    try:
        reader = PdfReader(BytesIO(path.read_bytes()), strict=True)
        _check(not reader.is_encrypted, "Encrypted PDF is unsupported.")
        _check(0 < len(reader.pages) <= 1000, "Empty or oversized PDF.")
        pages = []
        for page in reader.pages:
            content = page.get_contents()
            # A text layer alone isn't evidence of a text-only page. Look for
            # painted graphics, nested forms, invisible text and rotated layouts.
            _check(content is not None and len(content.get_data()) <= 8 * _MB
                   and not page.rotation, _PDF_ERROR)
            for args, op in content.operations:
                _check(op not in _PDF_GRAPHICS, _PDF_ERROR)
                if op == b"Tr":
                    _check(len(args) == 1 and args[0] in (0, 1, 2), _PDF_ERROR)
                elif op in (b"Tm", b"cm"):
                    _check(len(args) == 6 and args[1] == args[2] == 0, _PDF_ERROR)
            text = page.extract_text()
            _check(text and text.strip() and "\ufffd" not in text
                   and not re.search(r"[\x00-\x08\x0e-\x1f\ue000-\uf8ff]", text), _PDF_ERROR)
            pages.append(text.rstrip("\r\n"))
        return _plain("\n\n".join(pages) + "\n")
    except (PyPdfError, KeyError, IndexError, TypeError, RecursionError, zlib.error) as exc:
        raise ValueError(f"Cannot read PDF: {exc}") from exc


def load(path: Path, target_format: str) -> Document:
    fmt = path.suffix.lower().lstrip(".")
    if fmt == "pdf":
        _check(target_format == "txt", "PDF layout reconstruction and OCR are unsupported. "
               "Use --format txt for text-only PDFs.")
        return _pdf(path)
    _check(fmt in {"docx", "pptx", "xlsx", "epub", *_OD_TYPES}
           and (target_format == fmt or (fmt, target_format) == ("docx", "txt")),
           f"Unsupported document conversion: {fmt} -> {target_format}")
    pkg = _Package(path)
    if fmt == "docx":
        text = _word(pkg, target_format == "txt")
        if text is not None:
            return text
    elif fmt == "pptx":
        _slides(pkg)
    elif fmt == "xlsx":
        _sheets(pkg)
    elif fmt == "epub":
        _epub(pkg)
    else:
        _odf(pkg, fmt)
    _check(pkg.units, "No translatable text found in supported document parts.")
    return Document(pkg.units, pkg.write, pkg.validate)
