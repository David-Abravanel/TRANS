"""Plain text and delimited data. Keep original CSV syntax outside translated cells."""
import csv
from io import StringIO
import re

from .model import Document, protected_cell, read_text, write_text


def _docx(lines, path):
    from docx import Document as Word
    doc = Word()
    for line in lines:
        doc.add_paragraph(line)
    doc.save(path)


def _plain(text, encoding, target):
    parts = re.split(r"(\r\n|\n|\r)", text)
    slots = [i for i in range(0, len(parts), 2) if parts[i].strip()]

    def render(values):
        output = parts.copy()
        for i, value in zip(slots, values, strict=True):
            output[i] = value
        return output

    def write(values, path):
        output = render(values)
        if target == "docx":
            _docx(output[::2], path)
        else:
            write_text(path, "".join(output), encoding)

    def validate(values, path):
        if target == "docx":
            from docx import Document as Word
            valid = [p.text for p in Word(path).paragraphs] == render(values)[::2]
        else:
            valid = read_text(path) == ("".join(render(values)), encoding)
        if not valid:
            raise ValueError("Output text or paragraph boundaries changed.")

    return Document([parts[i] for i in slots], write, validate)


def _table(text, encoding, source, target):
    delimiter = "\t" if source == "tsv" else ","
    if source == "csv":
        try:
            delimiter = csv.Sniffer().sniff(text[:8192], delimiters=",;|\t").delimiter
        except csv.Error:
            if any(s in text for s in ";\t|"):
                raise ValueError("Ambiguous CSV delimiter or malformed records.") from None
    def parse(value):
        return list(csv.reader(StringIO(value, newline=""), delimiter=delimiter, strict=True))

    rows = parse(text)
    if not rows or not rows[0] or any(row and len(row) != len(rows[0]) for row in rows):
        raise ValueError("Expected a rectangular table with a header row.")
    identifiers = {j for j, header in enumerate(rows[0])
                   if re.search(r"(?:^|[_ -])(id|uuid|key|sku|code|url|email|ref|identifier|username)$",
                                header.strip(), re.I)}
    # csv.reader handles validation, escaped quotes and multiline cells. Retain the
    # original span of each token as well, including individually quoted fields.
    sep = re.escape(delimiter)
    token = re.compile(rf'("(?:[^"]|"")*"|[^{sep}\r\n]*)(?:{sep}|\r\n|\r|\n|\Z)')
    offsets = []
    cursor = 0
    for row in rows:
        for cell in row or [""]:
            match = token.match(text, cursor)
            if not match:
                raise ValueError("Cannot preserve CSV quoting.")
            raw = match.group(1)
            quoted = raw.startswith('"')
            if (raw[1:-1].replace('""', '"') if quoted else raw) != cell:
                raise ValueError("Unsupported CSV quoting.")
            if row:
                offsets.append((*match.span(1), quoted))
            cursor = match.end()
    if cursor != len(text):
        raise ValueError("Unconsumed CSV data.")

    slots, units = [], []
    pos = 0
    for i, row in enumerate(rows):
        for j, value in enumerate(row):
            span = offsets[pos]
            pos += 1
            if not i or j in identifiers or protected_cell(value):
                continue
            slots.append((i, j, *span))
            units.append(value)

    def render(values):
        result = [row.copy() for row in rows]
        chunks = []
        cursor = 0
        for (i, j, start, end, quoted), value in zip(slots, values, strict=True):
            if value.lstrip().startswith(("=", "+", "-", "@")):
                raise ValueError("Unsafe translated spreadsheet cell.")
            result[i][j] = value
            if quoted or any(x in value for x in (delimiter, '"', "\r", "\n")):
                value = '"' + value.replace('"', '""') + '"'
            chunks.extend([text[cursor:start], value])
            cursor = end
        chunks.append(text[cursor:])
        return result, "".join(chunks)

    def write(values, path):
        result, output = render(values)
        if target != "xlsx":
            write_text(path, output, encoding)
            return
        from openpyxl import Workbook
        book = Workbook()
        for i, row in enumerate(result, 1):
            for j, value in enumerate(row, 1):
                cell = book.active.cell(i, j, value)
                cell.data_type = "s"  # Never turn a CSV literal into an executable formula.
        book.save(path)
        book.close()

    def validate(values, path):
        expected, output = render(values)
        if target == "xlsx":
            from openpyxl import load_workbook
            book = load_workbook(path, read_only=True)
            try:
                sheet = book.active
                actual = [[c.value or "" for c in row] for row in sheet]
                valid = (actual == [row or [""] * len(rows[0]) for row in expected]
                         and not any(c.data_type == "f" for row in sheet for c in row))
            finally:
                book.close()
        else:
            rebuilt, codec = read_text(path)
            valid = rebuilt == output and codec == encoding and parse(rebuilt) == expected
        if not valid:
            raise ValueError("Table content or structure did not survive reconstruction.")

    return Document(units, write, validate)


def load(path, target_format):
    text, encoding = read_text(path)
    source = path.suffix[1:].lower()
    if source == "txt":
        return _plain(text, encoding, target_format)
    return _table(text, encoding, source, target_format)
