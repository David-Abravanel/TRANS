import os
import re
import shutil
import sys
import textwrap
import time
from contextlib import contextmanager


_HEBREW = re.compile(r"[\u05d0-\u05ea]")
# Never feed a path separator, escape sequence, flag, version, or number to
# the bidi algorithm. Keep a whole Hebrew phrase together, including niqqud.
_RUN = re.compile(r"[\u0591-\u05f4]+(?:[.,:;!?]?[ ]+[\u0591-\u05f4]+)*(?:[.,:;!?](?=\s|$))?")
_OPTION = re.compile(r"^(  -\S.*?  +| {21})(\S.*)$")


def _visual_order(stream):
    if not stream.isatty() or sys.platform != "win32":
        return False
    # Windows has no reliable per-terminal bidi capability query. Treat
    # conhost and Windows Terminal as fixed-cell; avoid double bidi on other hosts.
    mode = os.environ.get("TRANS_BIDI", "auto").lower()
    if mode != "auto":
        return mode == "visual"
    return bool(os.environ.get("WT_SESSION")) or not os.environ.get("TERM_PROGRAM")


def _wrap(line, width):
    if len(line) <= width:
        return [line]
    option = _OPTION.match(line)
    if option:
        prefix, body = option.groups()
        if width - len(prefix) >= 14:
            return textwrap.wrap(body, width, initial_indent=prefix,
                                 subsequent_indent=" " * len(prefix), break_on_hyphens=False)
        indent = "  " if width > 4 else ""
        return (textwrap.wrap(prefix.rstrip(), width, break_on_hyphens=False)
                + textwrap.wrap(body, width, initial_indent=indent,
                                subsequent_indent=indent, break_on_hyphens=False))
    return textwrap.wrap(line, width, break_on_hyphens=False) or [""]


def display(message, stream, width=None):
    """Build a throwaway presentation string. Redirected streams stay logical."""
    if not stream.isatty():
        return message
    if width is None:
        try:
            width = os.get_terminal_size(stream.fileno()).columns
        except (AttributeError, ValueError, OSError):
            width = shutil.get_terminal_size().columns
    width = max(1, width)
    visual = bool(_HEBREW.search(message)) and _visual_order(stream)
    if visual:
        try:
            from bidi import get_display
        except ImportError:
            visual = False
    # Wrap in logical order so the first row remains the first row. Rich adds
    # colors afterwards. Leave already styled ANSI sequences intact.
    lines = []
    for line in message.split("\n"):
        for part in ([line] if "\x1b" in line else _wrap(line, width)):
            if visual:
                part = _RUN.sub(lambda m: get_display(m[0], base_dir="R"), part)
            lines.append(part)
    return "\n".join(lines)


def clock(seconds):
    minutes, seconds = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02}"


class Terminal:
    def __init__(self, quiet, verbose):
        from rich.console import Console
        self.console = Console(stderr=True, markup=False, highlight=False)
        self.quiet, self.verbose = quiet, verbose
        self.prefix = ""
        self.index = self.total = 0
        self.name = ""
        self.multi = False
        self.subtitles = None
        self.start = time.monotonic()
        try:
            "⠋━✓→".encode(sys.stderr.encoding or "utf8")
            self.unicode = not self.console.legacy_windows
        except UnicodeError:
            self.unicode = False

    def say(self, message, *, force=False, style=None):
        if not self.quiet or force:
            text = display(message, self.console.file, self.console.width)
            if self.console.is_terminal:
                self.console.print(text, style=style, soft_wrap=True)
            else:
                print(text, file=self.console.file, flush=True)

    def debug(self, message):
        if self.verbose:
            self.say("  " + message, style="dim")

    def begin(self, version, total, directory):
        self.multi = directory or total > 1
        self.say(version + "\n", style="bold")
        if self.multi:
            self.say(f"  Processing {total} file{'s' if total != 1 else ''}\n")

    def file(self, index, total, path):
        self.prefix = f"[{index}/{total}]"
        self.index, self.total = index, total
        self.name = str(getattr(path, "name", path))
        self.subtitles = None
        if self.verbose:
            self.say(f"{self.prefix} {path}", style="bold")
        elif not self.multi:
            self.say(f"  {self.name}", style="bold")

    def pair(self, source, target):
        if self.verbose:
            self.debug(f"Source: {source} | Target: {target}")
        elif not self.multi:
            arrow = "→" if self.unicode else "->"
            self.say(f"  {source} {arrow} {target}\n")

    @contextmanager
    def translating(self):
        """One live region for the whole job, not a spinner per internal stage."""
        if self.quiet or self.verbose:
            yield
            return
        if not self.console.is_interactive:
            if not self.multi:
                self.say("  Translating...")
            yield
            return
        from rich.live import Live
        from rich.text import Text
        from rich.cells import cell_len

        frames = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏" if self.unicode else "|/-\\"

        def frame():
            width = max(1, self.console.width - 1)
            elapsed = time.monotonic() - self.start
            suffix = f"  {clock(elapsed)}" if width >= 29 else ""
            title = f"{self.prefix} {self.name}" if self.multi else "Translating"
            line = Text(display(title, self.console.file, max(width, len(title))), no_wrap=True)
            line.truncate(max(1, width - 4 - cell_len(suffix)), overflow="ellipsis" if self.unicode else "crop")
            text = Text("  " + frames[int(elapsed * 8) % len(frames)] + " ", style="cyan")
            text.append_text(line)
            text.append(suffix, style="dim")
            if self.multi and width >= 22:
                done = self.index - 1
                size = min(24, width - 19)
                filled = size * done // self.total
                full, empty = ("━", "─") if self.unicode else ("#", "-")
                bar = full * filled + empty * (size - filled)
                text.append(f"\n  Overall [{bar}] {done * 100 / self.total:3.0f}%")
            return text

        with Live(console=self.console, get_renderable=frame, transient=True, refresh_per_second=8):
            yield

    def saved(self, dest, *, verified=True):
        mark = "✓" if self.unicode else "OK"
        if self.verbose:
            self.say(f"  Output: {dest}", style="green")
        elif self.multi:
            status = "Verified" if verified else "Copied; no translatable text"
            self.say(f"  {self.prefix} {self.name}  {mark} {status}", style="green")
        else:
            status = "Translation verified" if verified else "Copied unchanged (no translatable text)"
            self.say(f"\n  {mark} {status}", style="green")
            if self.subtitles is not None:
                self.say(f"  {self.subtitles:,} subtitle cues · IDs and timing intact"
                         if self.unicode else f"  {self.subtitles:,} subtitle cues - IDs and timing intact")
            self.say(f"\n  Saved: {dest}")

    def skipped(self, reason):
        prefix = f"{self.prefix} {self.name}  " if self.multi else ""
        self.say(f"  {prefix}Skipped: {reason}", style="yellow")

    @contextmanager
    def stage(self, name, count=None):
        label = f"{self.prefix} {name}"
        started = time.monotonic()
        if self.quiet or (not self.verbose and count is None):
            yield lambda: None
            return
        if not self.console.is_interactive:
            self.say(label + (f" ({count} batches)" if count else ""))
            yield lambda: None
        else:
            from rich.progress import (Progress, SpinnerColumn, TextColumn, TimeElapsedColumn,
                                       BarColumn, TaskProgressColumn, ProgressColumn)
            from rich.text import Text

            class AsciiBar(ProgressColumn):
                def render(self, task):
                    done = int(task.percentage * 16 // 100)
                    return Text("[" + "#" * done + "-" * (16 - done) + "]")

            columns = [SpinnerColumn("dots" if self.unicode else "line"),
                       TextColumn("{task.description}", markup=False)]
            # The spinner represents the current unknown-duration operation; a bar
            # only counts completed submissions, never simulated server progress.
            if count and count > 1:
                if self.console.width >= 55:
                    columns.append(BarColumn(bar_width=None) if self.unicode else AsciiBar())
                if self.console.width >= 45:
                    columns.append(TextColumn("{task.completed}/{task.total}"))
                columns.append(TaskProgressColumn())
            if self.console.width >= 40:
                columns.append(TimeElapsedColumn())
            if self.console.width < 40:
                label = label[:max(1, self.console.width - 9)]
            with Progress(*columns, console=self.console, transient=True, refresh_per_second=8) as progress:
                task = progress.add_task(display(label, self.console.file, self.console.width), total=count)
                yield lambda: progress.advance(task)
            self.say(f"  {'✓' if self.unicode else 'OK'} {name}", style="green")
        self.debug(f"{name}: {time.monotonic() - started:.3f}s")

    def summary(self, successes, failed, skipped):
        if not self.multi and not self.verbose:
            self.say(f"  Time: {time.monotonic() - self.start:.1f}s", style="dim")
            return
        self.say(f"{successes} successful | {failed} failed | {skipped} skipped | "
                 f"{clock(time.monotonic() - self.start)}")
