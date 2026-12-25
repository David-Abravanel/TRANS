"""Conservative RTF 1 reader. Preserve the original byte stream around text runs."""
import re

from .model import Document


TOKEN = re.compile(r"\\([a-zA-Z]+)(-?\d+)? ?|\\'([0-9a-fA-F]{2})|\\([^a-zA-Z'])|[{}]|[^\\{}\r\n]+|[\r\n]+")
DESTINATIONS = set("""
fonttbl colortbl stylesheet listtable listoverridetable generator info filetbl
pict nonshppict shppict fldinst datafield latentstyles colorschememapping
themedata datastore rsidtbl revtbl xmlnstbl pntext listtext
""".split())
UNSAFE = set("bin object objdata htmlrtf upr ud fromhtml fromtext".split())


def _encode(text):
    out = []
    for c in text:
        if c in "{}\\":
            out.append("\\" + c)
        elif 32 <= ord(c) < 127:
            out.append(c)
        elif c in "\r\n\0":
            raise ValueError("Unexpected line break in RTF run.")
        else:
            raw = c.encode("utf-16-le")
            for i in range(0, len(raw), 2):
                out.append(f"\\u{int.from_bytes(raw[i:i+2], 'little', signed=True)}?")
    return "".join(out)


def _parse(raw):
    text = raw.decode("latin1")
    if not text.startswith(r"{\rtf1\ansi") or "\0" in text:
        raise ValueError("Expected RTF 1 ANSI document.")
    units, pieces, stack = [], [], []
    start = pos = 0
    decoded = []

    def flush():
        if not decoded:
            return
        value = "".join(decoded)
        decoded.clear()
        value = value.encode("utf-16-le", "surrogatepass").decode("utf-16-le")
        if any(c.isalpha() for c in value):
            pieces.append(len(units))
            units.append(value)
        else:
            pieces.append(text[start:pos])

    while pos < len(text):
        match = TOKEN.match(text, pos)
        if not match:
            raise ValueError("Malformed RTF control sequence.")
        token, word, number, escaped, symbol = match[0], *match.groups()
        end = match.end()
        char = None
        if token in ("{", "}"):
            if token == "{":
                if not stack and pos:
                    raise ValueError("Multiple RTF roots.")
                stack.append(stack[-1] if stack else False)
            elif not stack:
                raise ValueError("Unbalanced RTF group.")
            else:
                stack.pop()
        elif not stack:
            if token.strip():
                raise ValueError("Data outside RTF root.")
        elif word in UNSAFE:
            raise ValueError(f"Unsupported RTF destination or binary payload: {word}")
        elif word in DESTINATIONS or symbol == "*":
            stack[-1] = True
        elif not stack[-1]:
            if (word == "uc" and number != "1") or (word == "ansicpg" and number != "1252"):
                raise ValueError("RTF supports ANSI 1252 and single-character Unicode fallback only.")
            if word == "u":
                if not number or end >= len(text) or text[end] in "\\{}\r\n":
                    raise ValueError("Unsupported RTF Unicode fallback.")
                char = chr(int(number) & 65535)
                end += 1
            elif escaped:
                char = bytes([int(escaped, 16)]).decode("cp1252")
            elif symbol in ("\\", "{", "}"):
                char = symbol
            elif not word and not symbol and token[0] not in "\r\n":
                char = token.encode("latin1").decode("cp1252")
        if char is None:
            flush()
            pieces.append(text[pos:end])
        else:
            if not decoded:
                start = pos
            decoded.append(char)
        pos = end
    if stack or not units:
        raise ValueError("Unbalanced or empty RTF.")
    return units, pieces


def load(path, target_format):
    units, pieces = _parse(path.read_bytes())

    def render(values):
        if len(values) != len(units):
            raise ValueError("RTF text run count changed.")
        return "".join(_encode(values[p]) if isinstance(p, int) else p for p in pieces).encode("latin1")

    def validate(values, output):
        raw = output.read_bytes()
        if raw != render(values) or _parse(raw)[0] != values:
            raise ValueError("RTF text or structure changed during reconstruction.")

    return Document(units, lambda values, path: path.write_bytes(render(values)), validate)
