"""Keep structural literals local. Only plain text fragments enter the UI."""
from collections import Counter
import re

from .language import PATTERNS, target_script


LIMIT = 4400  # UTF-16 code units, safely below the website's 5,000-character field
WIRE_LIMIT = 4800
MARKER_WIDTH = 12
MAX_ROWS = 100
INVALID = re.compile(r"[\x00-\x1f\x7f-\x9f\ud800-\udfff\ufffd\ufffe\uffff]")
# Require a plausible suffix rather than treating every period as a hostname.
# No DNS lookup, network suffix-list refresh or placeholder sent to the site.
_SUFFIX = (r"[a-z]{2}|com|org|net|edu|gov|mil|int|biz|info|online|app|dev|site|"
           r"cloud|museum|name|travel|tech|shop|xyz|pro|news|store|media|mobi|"
           r"txt|srt|vtt|ass|ssa|sub|sbv|lrc|csv|tsv|pdf|docx?|xlsx?|pptx?|"
           r"od[stp]|rtf|epub|json|html?|xml|ya?ml|ini|log|zip|exe|mp[34]|mkv|jpe?g|png")
_TECH = (
    r'(?i:https?://|www\.)[^\s<>"`]+|(?<![\w.+-])[\w.+-]+@[\w.-]+\.\w+|'
    r'(?<![\w@.-])(?i:(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?:'
    + _SUFFIX + r'))(?![\w-])(?::\d+)?(?:[/?#][^\s<>"`]*)?|'
    r'(?<!\w)(?:[A-Za-z]:[\\/]|\\\\|\.{0,2}/)(?:[^<>"`\r\n|?*]+?\.[a-zA-Z0-9]{2,5}\b|[^\s<>"`]+)|'
    r"\b(?:[^\W_]+_[\w-]+|[A-Za-z]+[-.]?\d+[\w.-]*|[A-Za-z]+[a-z][A-Z]\w*|[a-z][A-Z]\w*)\b|"
    r"\b(?:[A-Z]\.){2,}|\b(?:[B-DF-HJ-NP-TV-Z]{2,6}|NASA|YIFY|USA|EU|UK|UN|"
    r"ISO|API|AI|ID|CPU|GPU|USB|HTTP|HTTPS|HTML|PDF|URL|BBC|IBM|FBI|CIA|NATO)\b|"
    r"\b\w+[®™]|\b\d+(?:[.,:/-]\d+)*%?"
)
TECHNICAL = re.compile(_TECH)
LITERAL = re.compile(
    _TECH + "|"
    r"\$\{[^{}\n]*\}|\{\{[^{}\n]*\}\}|\{[^{}\n]*\}|"
    r"%(?:\([^)]+\)|\d+\$)?[-+0-9.]*[sdif]|%[\w.]+%|"
    r"`[^`\n]+`|</?[a-zA-Z][^<>\n]*>|"
    r"\b(?:[01]?\d|2[0-3]):[0-5]\d(?::[0-5]\d)?\b|"
    r"\\[nrt]|\r\n?|\n|[\t\v\f\x1c-\x1e\x85\u2028\u2029]| {2,}"
)


def length(text):
    return len(text.encode("utf-16-le")) // 2


def validate_batch(lines, translated, target, *, seen=None, offset=0, pending=None,
                   confirmed=(), names=()):
    if len(translated) != len(lines):
        raise ValueError(f"Expected {len(lines)} translated segments, received {len(translated)}.")
    expected = target_script(target)
    if seen is None:
        seen = {}
    for i, (a, b) in enumerate(zip(lines, translated, strict=True), offset + 1):
        if not isinstance(b, str) or not b.strip() or b.splitlines() != [b]:
            raise ValueError(f"Empty or split response at segment {i}.")
        if INVALID.search(b):
            raise ValueError(f"Corrupt character at segment {i}.")
        if a == b and a in names:
            continue
        if a.strip().casefold() == b.strip().casefold():
            raise ValueError(f"Unchanged text at segment {i}.")
        letters_out = "".join(c for c in b if c.isalpha())
        if not expected.search(letters_out) and not (target == "ja" and PATTERNS["zh-CN"].search(letters_out)):
            raise ValueError(f"Missing target script at segment {i}.")
        letters = sum(c.isalpha() for c in a)
        if letters >= 16 and len(letters_out) < letters * .15:
            raise ValueError(f"Suspected truncation at segment {i}.")
        previous, index = seen.setdefault(b.strip(), (a, i))
        if previous != a and (a, b.strip()) not in confirmed:
            if pending is None:
                raise ValueError(f"Duplicate result at segment {i} for distinct source segment {index}.")
            # A collision is unresolved until both sources have independently
            # produced this value under fresh request boundaries.
            pending.setdefault(b.strip(), {previous: index}).setdefault(a, i)


def split_long(text):
    start = 0
    while length(text[start:start + LIMIT + 1]) > LIMIT:
        end = start + LIMIT
        if length(text[start:end]) > LIMIT:
            end = start + LIMIT // 2
        cut = text.rfind(" ", start, end + 1)
        if cut <= start:
            raise ValueError("Unbroken text exceeds the Google Translate text limit.")
        yield text[start:cut]
        start = cut
    yield text[start:]


def batches(lines):
    group, used = [], 0
    for text in lines:
        size = length(text)
        plain = used + size + bool(group)
        framed = plain + (len(group) + 2) * (MARKER_WIDTH + 1)
        if group and (plain > LIMIT or framed > WIRE_LIMIT or len(group) >= MAX_ROWS):
            yield group
            group, plain = [], size
        group.append(text)
        used = plain
    if group:
        yield group


def confirm_duplicates(pending, site, source, target):
    """Never place two sources sharing the same result in the same recheck."""
    confirmed = set()
    rounds = []
    for value, entries in pending.items():
        for n, (text, index) in enumerate(entries.items()):
            if n == len(rounds):
                rounds.append([])
            rounds[n].append((text, value, index))
    for checks in rounds:
        remaining = iter(checks)
        for group in batches(text for text, _, _ in checks):
            result = site.translate(group, source, target)
            validate_batch(group, result, target)
            for actual in result:
                text, expected, index = next(remaining)
                if actual.strip() != expected:
                    raise ValueError(f"Duplicate result could not be confirmed at segment {index}.")
                confirmed.add((text, expected))
    return confirmed


def retry_unchanged_clause(lines, results, site, source, target):
    """One bounded retry for an isolated unchanged compound line, never a replay."""
    if len(lines) != len(results) or len(lines) < 2:
        return results
    unchanged = [i for i, (a, b) in enumerate(zip(lines, results)) if a == b]
    if len(unchanged) != 1:
        return results
    i = unchanged[0]
    parts = re.split(r"([,;][ \t]+)", lines[i])
    clauses = parts[::2]
    if not 2 <= len(clauses) <= 4 or not all(any(c.isalpha() for c in s) for s in clauses):
        return results
    translated = site.translate(clauses, source, target)
    validate_batch(clauses, translated, target)
    parts[::2] = translated
    return [*results[:i], "".join(parts), *results[i+1:]]


class Plan:
    def __init__(self, units):
        self.lines = []
        self.templates = []
        for unit in units:
            pieces = []
            offset = 0
            for match in LITERAL.finditer(unit):
                start, end = match.span()
                if TECHNICAL.fullmatch(match[0]):
                    # Punctuation touching a local token must not disappear
                    # into the neighboring translated fragment.
                    while start > offset and unit[start-1] in "([«“\"'":
                        start -= 1
                    while end < len(unit) and unit[end] in ".,;!?)]»”\"'":
                        end += 1
                self._fragment(unit[offset:start], pieces)
                pieces.append(unit[start:match.start()])
                pieces.append(match.group())
                pieces.append(unit[match.end():end])
                offset = end
            self._fragment(unit[offset:], pieces)
            self.templates.append(pieces)
        if not self.lines and not any(s.strip() for s in units):
            raise ValueError("No translatable text found.")

    def _fragment(self, value, pieces):
        if not any(ch.isalpha() for ch in value):
            pieces.append(value)
            return
        for part in split_long(value):
            clean = part.strip()
            if not any(ch.isalpha() for ch in clean):
                pieces.append(part)
                continue
            start = part.index(clean)
            pieces.extend([part[:start], len(self.lines), part[start + len(clean):]])
            self.lines.append(clean)

    def batches(self):
        return batches(self.lines)

    def contextual_names(self):
        # An unchanged name can be valid. Repetition alone is not evidence:
        # require consistent capitalization inside two other English lines.
        candidates = {line: m[1] for line in self.lines
                      if (m := re.fullmatch(r"([A-Z][a-z]{2,})[.!?,…]*", line))}
        if not candidates:
            return set()
        inside, lowercase = Counter(), set()
        for line in self.lines:
            inside.update(set(re.findall(r"(?<=[a-z] )([A-Z][a-z]{2,})\b", line)))
            lowercase.update(re.findall(r"\b[a-z]{3,}\b", line))
        return {line for line, word in candidates.items()
                if inside[word] >= 2 and word.lower() not in lowercase}

    def restore(self, translated, target, *, confirmed=(), names=()):
        validate_batch(self.lines, translated, target, confirmed=confirmed, names=names)
        values = []
        for index, row in enumerate(self.templates, 1):
            value = "".join(translated[p] if isinstance(p, int) else p for p in row)
            tokens = Counter(p for p in row if isinstance(p, str) and TECHNICAL.fullmatch(p))
            if tokens:
                actual = Counter(m[0] for m in TECHNICAL.finditer(value))
                if any(actual[token] != count for token, count in tokens.items()):
                    raise ValueError(f"Protected token count changed in text unit {index}.")
            values.append(value)
        return values, 0
