"""Strict TeX and event-message subsets. Do not execute TeX or interpret log data."""
import re

from .model import Document, read_text, write_text


def _tex(text):
    from pylatexenc.latexwalker import (
        LatexWalker, LatexCharsNode, LatexEnvironmentNode, LatexGroupNode,
        LatexMacroNode, LatexCommentNode, LatexMathNode, LatexSpecialsNode,
    )
    nodes, _, _ = LatexWalker(text, tolerant_parsing=False).get_latex_nodes()
    roots = [n for n in nodes if isinstance(n, LatexEnvironmentNode) and n.environmentname == "document"]
    if len(roots) != 1:
        raise ValueError("Expected a single complete LaTeX document environment.")
    spans = []

    def visit(items):
        for n in items:
            if isinstance(n, LatexCharsNode):
                offset = n.pos
                for line in n.chars.splitlines(keepends=True):
                    if any(c.isalpha() for c in line):
                        spans.append((offset, offset + len(line.rstrip("\r\n"))))
                    offset += len(line)
            elif isinstance(n, LatexGroupNode):
                visit(n.nodelist)
            elif isinstance(n, LatexEnvironmentNode):
                if n.environmentname in {"itemize", "enumerate", "quote", "center", "abstract", "figure"}:
                    visit(n.nodelist)
                elif n.environmentname not in {"equation", "equation*", "align", "align*", "verbatim"}:
                    raise ValueError(f"Unsupported LaTeX environment: {n.environmentname}")
            elif isinstance(n, LatexMacroNode):
                if n.macroname in {"section", "subsection", "subsubsection", "chapter", "textbf",
                                   "textit", "emph", "underline", "caption", "footnote", "href"}:
                    args = n.nodeargd.argnlist if n.nodeargd else []
                    if not args or not isinstance(args[-1], LatexGroupNode):
                        raise ValueError(f"Expected grouped LaTeX argument: {n.macroname}")
                    visit(args[-1].nodelist)
                elif n.macroname not in {"label", "ref", "eqref", "cite", "url", "includegraphics",
                                         "item", "par", "newline", "newpage", "centering", "maketitle",
                                         "texttt", "\\", "%", "&", "#", "$", "_", "{", "}"}:
                    raise ValueError(f"Unsupported LaTeX command: {n.macroname}")
            elif not isinstance(n, (LatexCommentNode, LatexMathNode, LatexSpecialsNode)):
                raise ValueError("Unsupported LaTeX syntax.")
    visit(roots[0].nodelist)
    return spans


def _log(text):
    # Only a strict public-event format. Never attempt to strip arbitrary logs
    # (stack traces, fields, request data) and send the remainder.
    event = re.compile(r"\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d(?:\.\d+)?Z? "
                       r"(?:INFO|WARN|WARNING|ERROR) (?P<message>[^\W\d_][^\d_@=:/\\{}\[\]<>]*)")
    sensitive = re.compile(r"(?i)\b(?:password|token|secret|bearer|authorization|cookie|credential|key)\b")
    spans, offset = [], 0
    for line in text.splitlines(keepends=True):
        if line.strip():
            match = event.fullmatch(line.rstrip("\r\n"))
            if not match or sensitive.search(line):
                raise ValueError("Only public timestamped log messages without fields are accepted.")
            spans.append((offset + match.start("message"), offset + match.end("message")))
        offset += len(line)
    return spans


def load(path, target_format):
    text, encoding = read_text(path)
    parse = _tex if target_format == "tex" else _log
    spans = parse(text)
    units = [text[a:b] for a, b in spans]

    def render(values):
        chunks, pos = [], 0
        for (a, b), value in zip(spans, values, strict=True):
            if target_format == "tex" and re.search(r"[\\{}$&#^_%~]", value):
                raise ValueError("Translation could introduce LaTeX control syntax.")
            chunks.extend([text[pos:a], value])
            pos = b
        return "".join(chunks) + text[pos:]

    def validate(values, output):
        actual, codec = read_text(output)
        if (encoding != codec or actual != render(values)
                or [actual[a:b] for a, b in parse(actual)] != values):
            raise ValueError("Text changed the structure of the document.")

    return Document(units, lambda v, p: write_text(p, render(v), encoding), validate)
