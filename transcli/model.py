"""Local processors never call the browser. One unit is one plain-text line."""
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
import re


@dataclass
class Document:
    units: list[str]
    write: Callable[[list[str], Path], None]
    validate: Callable[[list[str], Path], None]


def read_text(path: Path) -> tuple[str, str]:
    raw = path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        codec = "utf-16-le" if raw[0] == 255 else "utf-16-be"
        return raw[2:].decode(codec), codec
    codec = "utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "utf-8"
    text = raw.decode(codec)
    if "\0" in text:
        raise ValueError("Binary or unsupported encoding. Use UTF-8 or UTF-16 with BOM.")
    return text, codec


def write_text(path: Path, text: str, codec: str):
    prefix = {"utf-16-le": b"\xff\xfe", "utf-16-be": b"\xfe\xff"}.get(codec, b"")
    path.write_bytes(prefix + text.encode(codec))


def protected_cell(value: str) -> bool:
    value = value.strip()
    return (not any(c.isalpha() for c in value)
            or value.startswith(("=", "+", "-", "@"))
            or bool(re.fullmatch(
                r"(?i:true|false|null)|[A-Z]{2,}|[a-z]+[A-Z]\w*|"
                r"[A-Za-z0-9_.-]*[_0-9][A-Za-z0-9_.-]*|"
                r"(?:[^ ]+!)?\$?[A-Za-z]{1,3}\$?\d+(?::\$?[A-Za-z]{1,3}\$?\d+)?|"
                r"[A-Za-z0-9]+(?:[-.:/][\w-]+)+", value)))
