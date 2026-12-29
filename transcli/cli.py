import argparse
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
import os
from pathlib import Path
import re
import signal
import sys
from tempfile import TemporaryDirectory
import traceback

from . import documents, formats, language
from .batches import LITERAL
from .browser import BrowserError, chromium
from .help import guide
from .terminal import Terminal, display

VERSION = "TRANS 1.0.0-rc.2"


def arguments(argv):
    parser = argparse.ArgumentParser(prog="trans", add_help=False, allow_abbrev=False,
                                     usage="trans PATH --to CODE [options] | trans --help")
    info = parser.add_mutually_exclusive_group()
    for option in ("version", "languages", "formats"):
        info.add_argument("--" + option, action="store_true")
    info.add_argument("-h", "--help", action="store_true")
    parser.add_argument("--help-lang", choices=("en", "he"), default="en")
    parser.add_argument("--details", action="store_true")
    parser.add_argument("path", type=Path, nargs="?")
    parser.add_argument("--from", dest="source", choices=language.LANGUAGES)
    parser.add_argument("--to", choices=language.LANGUAGES)
    parser.add_argument("--format", type=str.lower)
    parser.add_argument("-o", "--output", type=Path)
    parser.add_argument("-r", "--recursive", action="store_true")
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument("--timeout", type=int, default=45)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("-q", "--quiet", action="store_true")
    mode.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)
    if args.help or not argv:
        print(display(guide(args.help_lang), sys.stdout))
    elif args.version:
        print(VERSION)
    elif args.languages:
        for code, name in sorted(language.LANGUAGES.items()):
            print(f"{code:<8}{name}")
    elif args.formats:
        formats.describe(args.details)
    else:
        if not args.path or not args.to:
            parser.error("Specify PATH and --to CODE. See trans --help.")
        if args.details or not 1 <= args.timeout <= 3600:
            parser.error("--details requires --formats; --timeout must be between 1 and 3600.")
        if args.format is not None and args.format not in formats.REGISTRY:
            parser.error("Unknown output format. See trans --formats.")
        if args.path.is_symlink() or not (args.path.is_file() or args.path.is_dir()):
            parser.error("Expected an existing, non-link file or directory.")
        if args.path.is_dir() and args.output:
            parser.error("--output requires a single file.")
        if args.path.is_file() and args.recursive:
            parser.error("--recursive requires a directory.")
        return args
    return None


def scan(path, recursive):
    if path.is_file():
        return [path], 0
    paths = []
    skipped = 0
    for root, directories, files in path.walk(on_error=_raise):
        directories[:] = sorted(d for d in directories if recursive and not d.startswith(".")
                                and not (root / d).is_junction() and d != "node_modules")
        for name in sorted(files):
            item = root / name
            spec = formats.DELIVERY.get(item.suffix[1:].lower())
            if (not spec
                    or item.is_symlink() or not item.is_file()
                    or name.startswith((".", "~$")) or re.search("-TRANS-", name, re.I)):
                skipped += 1
            else:
                paths.append(item)
    return paths, skipped


def _raise(exc):
    raise exc


def destination(path, args):
    suffix = "." + args.format if args.format else path.suffix
    return args.output or path.with_name(f"{path.stem}-TRANS-{args.to.lower()}{suffix}")


def guard(path, dest, overwrite):
    if dest.is_symlink() or dest.resolve() == path.resolve() or (
            dest.exists() and path.samefile(dest)):
        raise ValueError("Refusing to overwrite the source or follow an output symlink.")
    if dest.exists():
        if not dest.is_file():
            raise ValueError("Output is not a regular file.")
        if not overwrite:
            raise FileExistsError(f"{dest} already exists. Use --overwrite to replace that output.")


@contextmanager
def staged_output(path, dest, args):
    dest.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".trans-", dir=dest.parent) as folder:
        candidate = Path(folder) / ("translated" + dest.suffix)
        yield candidate
        if not candidate.is_file() or not candidate.stat().st_size:
            raise ValueError("Missing or empty output.")
        guard(path, dest, args.overwrite)
        if args.overwrite:
            os.replace(candidate, dest)
        elif os.name == "nt":
            os.rename(candidate, dest)  # On Windows never replaces an existing file.
        else:
            os.link(candidate, dest)


def publish(path, dest, doc, values, args, ui):
    with staged_output(path, dest, args) as candidate:
        with ui.stage("Reconstructing"):
            doc.write(values, candidate)
        with ui.stage("Validating output"):
            doc.validate(values, candidate)


@dataclass
class Run:
    args: argparse.Namespace
    ui: Terminal
    stack: ExitStack
    site: object = None

    def get_site(self):
        if self.site is None:
            with self.ui.stage("Starting browser"):
                self.site = self.stack.enter_context(chromium(self.args.timeout, self.ui.debug, documents=True))
        return self.site

    def translate(self, path, dest):
        args, ui = self.args, self.ui
        ext = path.suffix[1:].lower()
        target = args.format or ext
        formats.check_delivery(ext, target)
        if dest.suffix[1:].lower() != target:
            raise ValueError(f"Output needs the .{target} extension. Select conversions with --format.")
        guard(path, dest, args.overwrite)
        if ext != target:
            ui.debug(f"{ext} -> {target}: saving Google's unmodified document.")
        with ui.stage(f"Reading {ext.upper()}"):
            units = documents.inspect_source(path)
        # Detection and eligibility only. These units never enter the upload.
        if not any(any(c.isalpha() for c in LITERAL.sub("", row)) for row in units):
            if ext != target:
                raise ValueError("No translatable text for a document upload.")
            ui.debug("Protected content only; no text sent to Google.")
            with staged_output(path, dest, args) as candidate:
                candidate.write_bytes(path.read_bytes())
            ui.saved(dest, verified=False)
            return True
        source = args.source
        if not source:
            with ui.stage("Detecting language"):
                source = language.vote(units, ui.debug)
        else:
            ui.debug("Source explicitly specified; skipped detection.")
        ui.pair(language.LANGUAGES[source], language.LANGUAGES[args.to])
        if source == args.to:
            ui.skipped("source and target match.")
            return False
        with ui.translating():
            with staged_output(path, dest, args) as candidate:
                documents.deliver(path, candidate, source, args.to, self.get_site, ui)
        ui.saved(dest)
        return True


def execute(args):
    ui = Terminal(args.quiet, args.verbose)
    ok = failed = skipped = excluded = 0
    paths = []
    processed = 0
    interrupted = False
    try:
        paths, excluded = scan(args.path, args.recursive)
        ui.begin(VERSION, len(paths), args.path.is_dir())
        outputs = [destination(p, args) for p in paths]
        if len(set(outputs)) != len(outputs):
            raise ValueError("Multiple inputs map to the same output. Run separately with -o.")
        with ExitStack() as stack:
            run = Run(args, ui, stack)
            for index, (path, dest) in enumerate(zip(paths, outputs), 1):
                ui.file(index, len(paths), path)
                processed = index
                try:
                    if run.translate(path, dest):
                        ok += 1
                    else:
                        skipped += 1
                except (BrowserError, ModuleNotFoundError):
                    raise
                except Exception as exc:
                    failed += 1
                    ui.say(f"Error: {path.name}: {exc}", force=True, style="red")
                    if args.verbose:
                        ui.debug(traceback.format_exc())
    except KeyboardInterrupt:
        interrupted = True
        skipped += len(paths) - ok - failed
        ui.say("Interrupted. Processing stopped.", force=True, style="yellow")
    except Exception as exc:
        failed += 1
        skipped += len(paths) - processed
        if isinstance(exc, ModuleNotFoundError):
            message = f"Missing library {exc.name}. Reinstall TRANS using the instructions in README.md."
        else:
            message = str(exc)
        name = paths[processed - 1].name + ": " if processed else ""
        ui.say(f"Stopped: {name}{message}", force=True, style="red")
        if args.verbose:
            ui.debug(traceback.format_exc())
    ui.summary(ok, failed, skipped + excluded)
    return 130 if interrupted else int(bool(failed))


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace", **({} if stream.isatty() else {"encoding": "utf-8"}))
    args = arguments(sys.argv[1:] if argv is None else argv)
    if not args:
        return 0
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, signal.default_int_handler)
    return execute(args)


def entrypoint():
    try:
        return main()
    except KeyboardInterrupt:
        return 130
    except ModuleNotFoundError as exc:
        raise SystemExit(f"TRANS: missing {exc.name}. Reinstall TRANS as described in README.md.") from exc
