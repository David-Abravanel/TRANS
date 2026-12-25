"""Locate character data in the original markup; never rewrite tags or attributes."""
import html
from html.parser import HTMLParser
import re
from xml.parsers import expat


_SKIP = {
    "script", "style", "pre", "code", "kbd", "samp", "var", "template", "noscript",
    "svg", "math", "iframe", "object", "textarea", "programlisting", "literal",
}
_VOID = {
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta",
    "param", "source", "track", "wbr",
}
_OPTIONAL = {
    "html", "head", "body", "li", "dt", "dd", "p", "rt", "rp", "optgroup", "option",
    "colgroup", "thead", "tbody", "tfoot", "tr", "td", "th",
}


def _opaque(name, attrs):
    return (
        name in _SKIP or "hidden" in attrs
        or attrs.get("translate") == "no" or attrs.get("translatable") == "false"
        or "notranslate" in (attrs.get("class") or "").split()
    )


def _escape(value):
    return html.escape(value, quote=False)


def _xml(edits, technical):
    text = edits.text
    lines = [0] + [m.end() for m in re.finditer(r"\r\n?|\n", text)]
    parser = expat.ParserCreate(namespace_separator="}")
    blocked = [False]
    cdata = False

    def start(tag, attrs):
        name = tag.rsplit("}", 1)[-1]
        blocked.append(blocked[-1] or _opaque(name.lower(), attrs) or technical(name))

    def chars(data):
        if blocked[-1] or not data.strip():
            return
        pos = lines[parser.CurrentLineNumber - 1] + parser.CurrentColumnNumber
        # Entity callbacks contain the decoded character, not its source spelling.
        if not cdata and text[pos] == "&":
            return
        if not text.startswith(data, pos):
            raise ValueError("Cannot locate XML character data.")
        edits.add(pos, pos + len(data), encode=_cdata if cdata else _escape)

    def set_cdata(enabled):
        nonlocal cdata
        cdata = enabled

    def forbid(*args):
        raise ValueError("XML document types and entity declarations are unsupported.")

    parser.StartDoctypeDeclHandler = forbid
    parser.ExternalEntityRefHandler = forbid
    parser.StartElementHandler = start
    parser.EndElementHandler = lambda tag: blocked.pop()
    parser.StartCdataSectionHandler = lambda: set_cdata(True)
    parser.EndCdataSectionHandler = lambda: set_cdata(False)
    parser.CharacterDataHandler = chars
    try:
        parser.Parse(text, True)
    except expat.ExpatError as exc:
        raise ValueError(f"Invalid XML: {exc}") from exc


def _cdata(value):
    return value.replace("]]>", "]]]]><![CDATA[>")


class _HTML(HTMLParser):
    def __init__(self, edits):
        super().__init__(convert_charrefs=False)
        self.edits = edits
        self.lines = [0] + [m.end() for m in re.finditer("\n", edits.text)]
        self.stack = []
        self.has_tags = False

    def handle_starttag(self, tag, attrs):
        self.has_tags = True
        if tag not in _VOID:
            skip = bool(self.stack and self.stack[-1][1]) or _opaque(tag, dict(attrs))
            self.stack.append((tag, skip))

    def handle_startendtag(self, tag, attrs):
        self.has_tags = True

    def handle_endtag(self, tag):
        for i in reversed(range(len(self.stack))):
            if self.stack[i][0] == tag:
                self.check_unclosed(i + 1)
                del self.stack[i:]
                return

    def check_unclosed(self, first):
        for tag, _ in self.stack[first:]:
            if tag not in _OPTIONAL:
                raise ValueError(f"Missing closing HTML tag: {tag}")

    def handle_data(self, data):
        if not data.strip() or (self.stack and self.stack[-1][1]):
            return
        row, col = self.getpos()
        start = self.lines[row - 1] + col
        self.edits.add(start, start + len(data), encode=_escape)


def markup(edits, xml, technical):
    if xml:
        _xml(edits, technical)
        return
    from lxml import etree

    parser = etree.HTMLParser(encoding="utf-8", no_network=True)
    try:
        etree.fromstring(edits.text.encode(), parser)
    except etree.XMLSyntaxError as exc:
        raise ValueError(f"Invalid HTML: {exc}") from exc
    for error in parser.error_log:
        # libxml2's HTML4 vocabulary doesn't include HTML5 and custom elements.
        if error.type_name != "HTML_UNKNOWN_TAG" and error.level_name in {"ERROR", "FATAL"}:
            raise ValueError(f"Invalid HTML: {error.message}")
    reader = _HTML(edits)
    reader.feed(edits.text)
    reader.close()
    reader.check_unclosed(0)
    if not reader.has_tags or reader.cdata_elem:
        raise ValueError("Missing HTML tags or unterminated script/style element.")


def _md():
    from markdown_it import MarkdownIt
    return MarkdownIt("commonmark").enable(["table", "strikethrough"])


def _md_escape(value):
    # Escape characters with inline meaning, table separators and block prefixes.
    value = re.sub(r"([\\`*_\[\]<>|~])", r"\\\1", value)
    value = re.sub(r"^([#+=-])", r"\\\1", value, flags=re.M)
    value = re.sub(r"&(?=#?\w+;)", r"\\&", value)
    return re.sub(r"^(\d+)([.)])(?=\s)", r"\1\\\2", value, flags=re.M)


_MD_LITERAL = re.compile(
    r"https?://[^\s<>]+|www\.[^\s<>]+|[\w.+-]+@[\w.-]+\.\w+|"
    r"\$\{[^{}\n]*\}|\{\{[^{}\n]*\}\}|\{[^{}\n]*\}|"
    r"\b[^\W_]+(?:_[^\W_]+)+\b|^\[[ xX]\](?=\s)", re.M
)


def _inline_ranges(md, src, env):
    """Record syntax consumed by MarkdownIt's inline rules, before token merging.

    Token contents alone are ambiguous: the same words may occur in a destination,
    title, code span and visible label, and escapes are already decoded there.
    """
    from markdown_it import rules_inline

    protected = []
    opaque = []

    def capture(name, rule):
        def wrapped(state, silent):
            start = state.pos
            if not rule(state, silent):
                return False
            if silent or state.src is not src:
                return True
            end = state.pos
            if name == "link":
                close = md.helpers.parseLinkLabel(state, start, True)
                # Shortcut/collapsed labels double as reference identifiers.
                if close >= 0 and src[close + 1:end] not in ("", "[]"):
                    protected.extend([(start, start + 1), (close, end)])
                    return True
            if name == "html_inline":
                tag = re.match(r"<(/?)([\w-]+)", src[start:end])
                if tag and tag[2].lower() in _SKIP:
                    if tag[1] and opaque:
                        start = opaque.pop()
                    elif not tag[1]:
                        opaque.append(start)
            protected.append((start, end))
            return True
        return wrapped

    for name, rule in (
        ("backticks", rules_inline.backtick), ("escape", rules_inline.escape),
        ("entity", rules_inline.entity), ("html_inline", rules_inline.html_inline),
        ("autolink", rules_inline.autolink), ("link", rules_inline.link),
        ("image", rules_inline.image), ("emphasis", rules_inline.emphasis.tokenize),
        ("strikethrough", rules_inline.strikethrough.tokenize),
    ):
        md.inline.ruler.at(name, capture(name, rule))
    md.inline.parse(src, md, env, [])
    protected.extend((start, len(src)) for start in opaque)
    protected.extend(match.span() for match in _MD_LITERAL.finditer(src))
    pos = 0
    for left, right in sorted(protected):
        if left > pos:
            yield pos, left
        pos = max(pos, right)
    if pos < len(src):
        yield pos, len(src)


def _without_front_matter(text):
    # Treat leading YAML front matter as metadata, not setext heading text.
    if text.startswith(("---\n", "---\r")):
        end = re.search(r"^(?:---|\.\.\.)[ \t]*\r?$", text[3:], re.M)
        if end:
            stop = end.end() + 3
            return re.sub(r"[^\r\n]", " ", text[:stop]) + text[stop:]
    return text


def markdown(edits):
    md = _md().disable("inline")
    env = {}
    tokens = md.parse(_without_front_matter(edits.text), env)
    lines = [0] + [m.end() for m in re.finditer(r"\r\n?|\n", edits.text)] + [len(edits.text)]
    cursor = 0
    table = False
    for token in tokens:
        if token.type in ("table_open", "table_close"):
            table = token.type == "table_open"
        if token.type != "inline" or not token.content:
            continue
        # GFM removes the escape before a literal pipe when parsing table cells.
        src = token.content.replace("|", r"\|") if table else token.content
        ranges = list(_inline_ranges(md, src, env))
        # Block syntax (quotes, list markers, heading prefixes) is absent from
        # inline.content. Align each line independently, advancing across cells.
        offset = 0
        for row, content in enumerate(src.split("\n"), token.map[0]):
            first, last = max(cursor, lines[row]), lines[row + 1]
            start = edits.text.find(content, first, last)
            if start < 0:
                raise ValueError("Cannot safely locate Markdown source text.")
            cursor = start + len(content)
            for left, right in ranges:
                a, b = max(0, left - offset), min(len(content), right - offset)
                if a < b:
                    edits.add(start + a, start + b, encode=_md_escape)
            offset += len(content) + 1


def to_html(text):
    md = _md()
    md.options["html"] = False  # Do not activate raw HTML embedded in Markdown.
    return '<!doctype html>\n<html><head><meta charset="utf-8"></head><body>\n' + (
        md.render(_without_front_matter(text)) + "</body></html>\n"
    )
