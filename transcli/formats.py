from dataclasses import dataclass
from importlib import import_module


@dataclass(frozen=True)
class Format:
    processor: str | None
    layout: str
    notes: str
    dependency: str = "stdlib"
    conversions: tuple[str, ...] = ()
    same: bool = True
    validation: str = "Google EN->HE sample and local fixture"
    level: str = "Experimental"

    @property
    def input(self):
        return self.processor is not None

    @property
    def output(self):
        return self.input and self.same


REGISTRY = {}


def register(names, *args, **kwargs):
    for name in names.split():
        REGISTRY[name] = Format(*args, **kwargs)


register("txt", "plain", "line breaks", "Plain text; no OCR", conversions=("docx",),
         validation="Google EN->HE and local tests", level="Stable")
register("csv tsv", "plain", "cells/quotes", "First row is a header; identifier detection is heuristic",
         conversions=("xlsx",))
register("srt", "subtitles", "cue IDs/times", "Single upload; Google may change tags. DOCX returns raw download",
         "Chrome + python-docx", ("vtt", "docx"), validation="Check formatting manually")
register("vtt", "subtitles", "timing/tags", "WebVTT cues", conversions=("srt",))
register("ass ssa", "subtitles", "events/styles", "Dialogue events only")
register("sub", "subtitles", "frame timings", "Text MicroDVD only; not VobSub")
register("sbv lrc", "subtitles", "time markers", "Timed text only")
register("md markdown", "structured", "Markdown", "Prose, not code or URLs", "markdown-it-py", ("html",))
register("json", "structured", "structure", "String values; keys excluded")
register("yaml yml", "structured", "structure", "Safe YAML string values", "ruamel.yaml")
register("xml", "structured", "markup", "Text nodes; no XML DTD")
register("html htm", "structured", "markup", "Visible text only; no stylesheet evaluation", "lxml")
register("docx", "office", "Google output", "Single upload; entire document sent; layout may change",
         "Chrome + lxml", ("txt",), validation="Raw download; check formatting manually")
register("odt odp ods", "office", "package", "ODF text; check reflow and objects", "lxml")
register("pptx", "office", "package", "Check text overflow in slides", "lxml",
         validation="Google EN->HE title and notes; local fixtures")
register("xlsx", "office", "package", "String cells; check identifier selection", "lxml + openpyxl",
         validation="Google EN->HE text and formula; local fixtures")
register("epub", "office", "package", "Unencrypted XHTML content only", "lxml")
register("pdf", "office", "none", "Text extraction only; scans require external OCR",
         "pypdf + lxml", ("txt",), same=False, validation="Google EN->HE TXT export; local OCR rejection")


def unsupported(names, reason):
    register(names, None, "none", reason, "n/a", same=False, level="Unsupported", validation="not available")


unsupported("doc xls ppt", "Legacy binary Office: export to an Open XML format first")
register("rtf", "rtf", "groups/styles", "RTF 1 ANSI 1252 and Unicode with one fallback; no binary data")
register("tex", "prose", "prose", "Restricted LaTeX document body only; no macro expansion", "pylatexenc")
register("log", "prose", "time/level", "Single explicit file only: public timestamped event messages")
register("ini properties", "structured", "keys/comments", "Single-line user-facing keys only; no escapes")


# A local reader/exporter is not proof of a safe translation route.
DELIVERY = {
    "txt": Format("plain", "line boundaries", "Google may change literals and URLs",
                  "python-docx", ("docx",), validation="Review numbers and names"),
    "srt": Format("subtitles", "cue IDs and times", "Google may change or drop formatting tags",
                  "python-docx", ("docx",), validation="EN to HE: 1,869 cues"),
    "docx": Format("office", "Google output", "Original Word file uploaded; check tables and reflow",
                   "lxml", validation="EN to HE; raw download"),
    "pptx": Format("office", "Slide XML, order and binary objects", "Google may reflow text; review fit",
                   "lxml", validation="EN to HE: 2 slides, table, notes and image"),
    "pdf": Format("native_pdf", "Page geometry and text", "Simple text PDFs only; no OCR, graphics or forms",
                  "pypdf", validation="EN to HE: 2 pages; no layout guarantee"),
}


def limitation(name):
    for names, reason in (
        ("doc xls ppt", "Legacy binary; no local reader or direct upload"),
        ("xlsx", "Google changed sheet names, a reference formula and an identifier in testing"),
        ("vtt ass ssa sub sbv lrc", "No verified round trip for timing, styling and speaker syntax"),
        ("md markdown tex", "Document conversion can break markup, links or code"),
        ("csv tsv", "Workbook conversion can change quoting, cell types or identifiers"),
        ("json xml html htm yaml yml ini properties", "Unprotected syntax, keys or identifiers could change"),
        ("rtf odt ods odp epub", "No verified conversion preserving package structure or layout"),
        ("log", "Event fields and identifiers could change; no direct upload"),
    ):
        if name in names.split():
            return reason
    return "No verified document route; see --formats"


def check_delivery(source, target):
    spec = DELIVERY.get(source)
    if not spec:
        raise ValueError(f"Unsupported .{source}: {limitation(source)}")
    if source != target and target not in spec.conversions:
        raise ValueError(f"Unsupported conversion .{source} -> .{target}. See --formats.")


def describe(details):
    from rich.console import Console
    console = Console(highlight=False, markup=False)
    console.print("Document translation", style="bold")
    console.print("One upload per file (10 MB max). Chrome for Windows runs in the background.\n")
    wide = console.width >= 58
    if wide:
        console.print(f"{'Format':<12}{'Level':<15}{'Input':<8}{'Output':<13}Route", style="bold")
    for name in sorted(REGISTRY, key=lambda key: (key not in DELIVERY, key)):
        spec = DELIVERY.get(name)
        level = spec.level if spec else "Unsupported"
        route = ("via DOCX" if name in ("srt", "txt") else "direct") if spec else "-"
        output = ", ".join((name, *spec.conversions)) if spec else "-"
        if wide:
            console.print(f"{name:<12}{level:<15}{'yes' if spec else 'no':<8}{output:<13}{route}")
        else:
            console.print(f"{name}  {level}")
            console.print(f"  {name} -> {output} ({route})" if spec else "  No input/output")
        if details:
            note = (f"{spec.notes}. {spec.layout}. {spec.validation}" if spec else limitation(name))
            console.print(f"  {note}.", style="dim")
    console.print("\nStable: verified within documented limits. Experimental: review results.")
    console.print("Unsupported: no document route. Use --formats --details for limitations.")


def check(source, target):
    spec = REGISTRY.get(source)
    if not spec or not spec.input:
        raise ValueError(f"Unsupported .{source}: {spec.notes if spec else 'see --formats'}")
    if source == target and spec.same:
        return
    if target not in spec.conversions:
        hint = " Use --format txt for text PDFs. Scanned documents require OCR." if source == "pdf" else ""
        raise ValueError(f"Unsupported conversion .{source} -> .{target}.{hint}")


def load(path, target):
    source = path.suffix[1:].lower()
    check(source, target)
    module = import_module("." + REGISTRY[source].processor, __package__)
    return module.load(path, target)
