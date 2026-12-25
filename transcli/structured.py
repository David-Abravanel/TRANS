"""Translate scalar text without reserializing the rest of the document."""
import configparser
import json
import re
from pathlib import Path

from . import markup
from .batches import LITERAL
from .model import Document, read_text, write_text


_FAMILIES = {"htm": "html", "markdown": "md", "yml": "yaml"}
_TECHNICAL = {
    "id", "ids", "uuid", "guid", "key", "keys", "slug", "type", "kind", "class",
    "code", "sku", "ref", "href", "src", "url", "uri", "path", "file", "filename",
    "email", "locale", "language", "lang", "version", "format", "charset", "encoding",
    "token", "password", "secret", "hash", "style", "script", "command", "regex",
    "namespace", "identifier", "username", "host", "port", "color", "icon", "enum",
}
_IDENTIFIER = re.compile(
    r"(?:mailto:|[a-z]+://)\S+|\S+@\S+|(?:[A-Za-z]:)?[\\/]\S*|"
    r"[A-Za-z0-9]+(?:[._:/\\-][\w.-]+)+|[a-z]+[A-Z]\w*|"
    r"(?=[\w-]*\d)[A-Za-z0-9_-]+|(?:true|false|null|none)"
)
_YAML_TAGS = {f"tag:yaml.org,2002:{tag}" for tag in (
    "seq", "map", "str", "int", "float", "bool", "null", "timestamp", "binary", "merge"
)}


def _technical(key):
    parts = re.split(r"[\s_.:-]+|(?<=[a-z])(?=[A-Z])", key)
    return parts[-1].lower() in _TECHNICAL


class _Edits:
    """Source offsets and templates for decoded strings, including escaped newlines."""

    def __init__(self, text):
        self.text = text
        self.units = []
        self.spans = []

    def add(self, start, end, value=None, encode=str):
        if value is None:
            value = self.text[start:end]
        pieces = []
        first = len(self.units)
        def fragment(line):
            clean = line.strip()
            if not any(c.isalpha() for c in clean) or _IDENTIFIER.fullmatch(clean):
                pieces.append(line)
            else:
                left = line.index(clean)
                pieces.extend([line[:left], len(self.units), line[left + len(clean):]])
                self.units.append(clean)

        for line in value.splitlines(keepends=True):
            if _IDENTIFIER.fullmatch(line.strip()):
                pieces.append(line)
                continue
            pos = 0
            for match in LITERAL.finditer(line):
                fragment(line[pos:match.start()])
                pieces.append(match.group())
                pos = match.end()
            fragment(line[pos:])
        if len(self.units) > first:
            self.spans.append((start, end, pieces, encode, value))

    def render(self, translated):
        if len(translated) != len(self.units) or any(
            not s.strip() or "\0" in s or s.splitlines() != [s] for s in translated
        ):
            raise ValueError("Expected one nonempty translation per text line.")
        result, pos = [], 0
        for start, end, pieces, encode, original in sorted(self.spans, key=lambda s: s[0]):
            if start < pos:
                raise ValueError("Overlapping text spans.")
            result.append(self.text[pos:start])
            value = "".join(translated[p] if isinstance(p, int) else p for p in pieces)
            result.append(self.text[start:end] if value == original else encode(value))
            pos = end
        return "".join(result) + self.text[pos:]


def _quote(value):
    return json.dumps(value, ensure_ascii=False)


def _json(edits):
    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError("Duplicate JSON key.")
        return obj

    def invalid(value):
        raise ValueError(f"Invalid JSON constant: {value}")

    text = edits.text
    root = json.loads(text, object_pairs_hook=unique, parse_constant=invalid)
    # Visit strings (including keys) in the same order as the validated input.
    pos = 0

    def visit(value, protected=False):
        nonlocal pos
        if isinstance(value, dict):
            for key, child in value.items():
                visit(key, True)
                visit(child, protected or _technical(key))
        elif isinstance(value, list):
            for child in value:
                visit(child, protected)
        elif isinstance(value, str):
            start = text.index('"', pos)
            _, pos = json.decoder.scanstring(text, start + 1)
            if not protected:
                edits.add(start, pos, value, _quote)

    visit(root)


def _yaml(edits):
    from ruamel.yaml import YAML, YAMLError
    from ruamel.yaml.nodes import MappingNode, ScalarNode, SequenceNode
    from ruamel.yaml.tokens import ScalarToken

    # Compose, never construct arbitrary Python objects. Aliases share a node:
    # edit each anchor once and protect values also referenced as keys or IDs.
    text = edits.text
    scalars = {}
    protected = set()
    visited = set()
    active = set()

    def visit(node, skip=False):
        if node in active:
            raise ValueError("Recursive YAML aliases are unsupported.")
        if (node, skip) in visited:
            return
        visited.add((node, skip))
        active.add(node)
        if node.tag not in _YAML_TAGS:
            raise ValueError("Unsupported YAML tag.")
        if isinstance(node, MappingNode):
            keys = set()
            for key, child in node.value:
                if not isinstance(key, ScalarNode) or (key.tag, key.value) in keys:
                    raise ValueError("Duplicate or complex YAML key.")
                keys.add((key.tag, key.value))
                visit(key, True)
                visit(child, skip or _technical(key.value))
        elif isinstance(node, SequenceNode):
            for child in node.value:
                visit(child, skip)
        elif node.tag == "tag:yaml.org,2002:str":
            if skip:
                protected.add(node)
            scalars[node.end_mark.index] = node
        active.remove(node)

    try:
        for root in YAML(typ="safe", pure=True).compose_all(text):
            visit(root)
        if not visited:
            raise ValueError("Empty YAML document.")
        for token in YAML(typ="safe", pure=True).scan(text):
            if not isinstance(token, ScalarToken):
                continue
            end = token.end_mark.index
            node = scalars.get(end)
            if node is None or node in protected:
                continue
            start = token.start_mark.index
            if token.style in ("|", ">"):
                # Keep the chomping marker, indentation, folding and line endings.
                header = text[start:end].splitlines(keepends=True)[0]
                edits.add(start + len(header), end)
            elif token.style == "'":
                edits.add(start, end, node.value, lambda s: "'" + s.replace("'", "''") + "'")
            else:
                # Quoting also prevents a translated string becoming a boolean or key.
                edits.add(start, end, node.value, _quote)
    except YAMLError as exc:
        raise ValueError(f"Invalid YAML: {exc}") from exc


def _settings(edits, ini):
    """Strict, unescaped single-line key/value subset; refuse ambiguous syntax."""
    comments = ("#", ";" if ini else "!")
    parser = configparser.ConfigParser(interpolation=None, comment_prefixes=comments)
    parser.optionxform = str
    try:
        parser.read_string(edits.text if ini else "[strings]\n" + edits.text)
    except configparser.Error as exc:
        raise ValueError(f"Invalid settings: {exc}") from exc
    pos = 0
    for line in edits.text.splitlines(keepends=True):
        start = pos
        pos += len(line)
        line = line.rstrip("\r\n")
        if not line.strip() or line.lstrip().startswith(comments):
            continue
        if ini and re.fullmatch(r"\[[^][]+\]\s*", line):
            continue
        match = re.fullmatch(r"([\w.-]+)\s*[:=]\s*(.*)", line)
        if not match or "\\" in line:
            raise ValueError("Expected unique, unescaped single-line settings.")
        # Arbitrary config values can be credentials or operational switches.
        key = re.split(r"[._-]", match[1].lower())[-1]
        if key not in {
            "title", "message", "label", "description", "text", "caption", "tooltip",
            "help", "greeting", "welcome", "prompt", "summary", "hint", "body",
        }:
            continue
        value = match[2]
        if ini:
            value = re.split(r"\s[;#]", value, maxsplit=1)[0]
            if value.startswith(("'", '"', "#", ";")):
                continue
        left = start + match.start(2)
        edits.add(left, left + len(value))


def _parse(text, fmt):
    if not text.strip() or "\0" in text:
        raise ValueError("Empty or binary document.")
    edits = _Edits(text)
    if fmt == "json":
        _json(edits)
    elif fmt == "yaml":
        _yaml(edits)
    elif fmt in {"ini", "properties"}:
        _settings(edits, fmt == "ini")
    elif fmt in {"xml", "html"}:
        markup.markup(edits, fmt == "xml", _technical)
    elif fmt == "md":
        markup.markdown(edits)
    else:
        raise ValueError(f"Unsupported structured format: {fmt}")
    return edits


def load(path: Path, target_format: str) -> Document:
    source = path.suffix[1:].lower()
    source = _FAMILIES.get(source, source)
    target = _FAMILIES.get(target_format, target_format)
    if source != target and (source, target) != ("md", "html"):
        raise ValueError(f"Unsupported conversion: {source} to {target}")
    text, codec = read_text(path)
    edits = _parse(text, source)
    if source != target:
        codec = "utf-8"

    def render(translated):
        result = edits.render(translated)
        return markup.to_html(result) if source != target else result

    def write(translated, output):
        write_text(output, render(translated), codec)

    def validate(translated, output):
        actual, actual_codec = read_text(output)
        _parse(actual, target)
        if actual_codec != codec or actual != render(translated):
            raise ValueError("Reopened document does not match the expected translation.")

    return Document(edits.units, write, validate)
