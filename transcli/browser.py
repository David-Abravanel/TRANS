"""One owned browser per command. Only interact with Google Translate's public UI."""
import os
from pathlib import Path
import re
import secrets
import signal
import socket
import subprocess
import time
from contextlib import contextmanager
from tempfile import TemporaryDirectory
from urllib.parse import urlencode, urlsplit
from uuid import uuid4

from .batches import MARKER_WIDTH, MAX_ROWS, WIRE_LIMIT, length


class BrowserError(RuntimeError):
    """Stop the entire run, including queued files, on website or browser errors."""


def _job(driver):
    import win32api
    import win32job
    job = win32job.CreateJobObject(None, "TRANS-" + uuid4().hex)
    info = win32job.QueryInformationJobObject(job, win32job.JobObjectExtendedLimitInformation)
    info["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    win32job.SetInformationJobObject(job, win32job.JobObjectExtendedLimitInformation, info)
    handle = win32api.OpenProcess(0x0101, False, driver.pid)
    try:
        win32job.AssignProcessToJobObject(job, handle)
    finally:
        handle.Close()
    return job


def _reap(job, observed, debug):
    import psutil
    if job is not None:
        import win32job
        try:
            if win32job.QueryInformationJobObject(
                    job, win32job.JobObjectBasicAccountingInformation)["ActiveProcesses"]:
                win32job.TerminateJobObject(job, 1)
                deadline = time.monotonic() + 3
                while win32job.QueryInformationJobObject(
                        job, win32job.JobObjectBasicAccountingInformation)["ActiveProcesses"]:
                    if time.monotonic() >= deadline:
                        raise BrowserError("Browser job still has active processes after shutdown.")
                    time.sleep(.05)
        finally:
            job.Close()
    _, alive = psutil.wait_procs(observed, timeout=3)
    for proc in alive:
        try:
            proc.kill()
        except psutil.NoSuchProcess:
            pass
    # On Windows the job can already be empty while a terminating Chrome
    # process is still releasing its profile lock under heavy I/O.
    _, alive = psutil.wait_procs(alive, timeout=12)
    debug(f"Shutdown: {len(observed)} tracked processes; {len(alive)} remaining.")
    if alive:
        raise BrowserError("Could not confirm shutdown of the browser process tree.")


def _cleanup_profile(scratch):
    deadline = time.monotonic() + 8
    while True:
        try:
            scratch.cleanup()
            return
        except PermissionError:
            if os.name != "nt" or time.monotonic() >= deadline:
                raise
            time.sleep(.2)


def _desktop_chrome(pw, profile, job, observed, timeout, desktop_name):
    """Start an isolated Windows Chrome; never attach to the user's browser."""
    import psutil
    import win32con
    import win32job
    import win32process

    candidates = (Path(os.environ[key]) / "Google/Chrome/Application/chrome.exe"
                  for key in ("LOCALAPPDATA", "ProgramFiles", "ProgramFiles(x86)") if key in os.environ)
    exe = next((p for p in candidates if p.is_file()), None)
    if not exe:
        raise BrowserError("Google Chrome is required for document uploads. Install Chrome for Windows.")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    command = subprocess.list2cmdline([
        str(exe), f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check",
        f"--remote-debugging-port={port}", "about:blank",
    ])
    # Put Chrome in the same kill-on-close job as Playwright before it can spawn children.
    startup = win32process.STARTUPINFO()
    startup.lpDesktop = desktop_name
    # A separately launched Chrome doesn't inherit the Playwright driver's
    # temp root. Include its scoped_dir files in the same cleanup boundary.
    env = dict(os.environ, TMP=str(profile.parent), TEMP=str(profile.parent),
               TMPDIR=str(profile.parent))
    process, thread, pid, _ = win32process.CreateProcess(
        str(exe), command, None, None, False,
        win32process.CREATE_SUSPENDED | win32con.CREATE_UNICODE_ENVIRONMENT, env, None,
        startup)
    try:
        win32job.AssignProcessToJobObject(job, process)
        proc = psutil.Process(pid)
        observed.add(proc)
        win32process.ResumeThread(thread)
    except BaseException:
        win32process.TerminateProcess(process, 1)
        raise
    finally:
        process.Close()
        thread.Close()
    deadline = time.monotonic() + timeout
    while proc.is_running() and time.monotonic() < deadline:
        if any(c.status == psutil.CONN_LISTEN and c.laddr == ("127.0.0.1", port)
               for c in proc.net_connections(kind="tcp4")):
            return pw.chromium.connect_over_cdp(
                f"http://127.0.0.1:{port}", is_local=True, timeout=timeout * 1000)
        time.sleep(0.1)
    raise BrowserError("Could not connect to the temporary Chrome window.")


@contextmanager
def chromium(timeout, debug, *, documents=False):
    import psutil
    from playwright.sync_api import sync_playwright, Error
    pw = driver = job = browser = context = desktop = None
    observed = set()
    # A Windows console break can kill the driver before it removes its
    # profile. Give it an owned temp root that we can remove after reaping.
    scratch = TemporaryDirectory(prefix="trans-playwright-")
    try:
        root = psutil.Process()
        existing = set(root.children())
        previous_temp = {key: os.environ.get(key) for key in ("TMP", "TEMP", "TMPDIR")}
        try:
            os.environ.update(dict.fromkeys(previous_temp, scratch.name))
            pw = sync_playwright().start()
        finally:
            for key, value in previous_temp.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
        driver, = set(root.children()) - existing
        observed.add(driver)
        if os.name == "nt":
            job = _job(driver)
        if documents:
            if job is None:
                raise BrowserError("Document uploads require Chrome on Windows.")
            import win32con
            import win32service
            # Never switch the user's desktop. Keep the desktop handle alive until
            # the entire browser job is closed, including on Ctrl+C.
            name = "TRANS-" + uuid4().hex
            try:
                desktop = win32service.CreateDesktop(name, 0, win32con.GENERIC_ALL, None)
            except (OSError, win32service.error) as exc:
                raise BrowserError("Could not create an isolated Windows desktop. No visible fallback.") from exc
            browser = _desktop_chrome(pw, Path(scratch.name) / "profile", job, observed, timeout, name)
            context, = browser.contexts
        else:
            browser = pw.chromium.launch(headless=True, handle_sigint=False, handle_sigterm=False)
            context = browser.new_context(locale="en-US", accept_downloads=False)
        context.set_default_timeout(timeout * 1000)
        page = context.pages[0] if context.pages else context.new_page()
        observed.update(driver.children(recursive=True))
        debug(f"{'Chrome CDP (background desktop)' if documents else 'Chromium'} {browser.version}; "
              f"temporary profile, driver PID {driver.pid}.")
        yield Website(page)
    except Error as exc:
        if documents:
            raise BrowserError("Playwright could not start or connect to desktop Chrome.") from exc
        raise BrowserError("Chromium failed. Run install.ps1 to install the matching browser.") from exc
    finally:
        # A second interrupt must not strand the process tree during teardown.
        signals = [signal.SIGINT, signal.SIGTERM]
        if hasattr(signal, "SIGBREAK"):
            signals.append(signal.SIGBREAK)
        previous = {s: signal.signal(s, signal.SIG_IGN) for s in signals}
        try:
            for owner in tuple(observed):
                try:
                    observed.update(owner.children(recursive=True))
                except psutil.Error:
                    pass
            if documents and browser:
                try:
                    browser.new_browser_cdp_session().send("Browser.close")
                except Error:
                    pass  # The job also covers a window closed mid-request.
            for resource in (None if documents else context, browser, pw):
                if resource is not None:
                    try:
                        resource.stop() if resource is pw else resource.close()
                    except Exception as exc:
                        debug(f"Close: {type(exc).__name__}: {exc}")
        finally:
            try:
                try:
                    _reap(job, observed, debug)
                finally:
                    try:
                        if desktop is not None:
                            desktop.CloseDesktop()
                    finally:
                        _cleanup_profile(scratch)
            finally:
                for sig, handler in previous.items():
                    signal.signal(sig, handler)


def site_code(code):
    return {"he": "iw", "id": "id"}.get(code, code)


class Website:
    def __init__(self, page):
        self.page = page
        self.pair = None
        # Never reuse a boundary in this browser, even for identical input.
        self.sequence = 100_000_000 + secrets.randbelow(800_000_000)

    def _submission(self, lines):
        if not 0 < len(lines) <= MAX_ROWS or any(len(s.splitlines()) != 1 for s in lines):
            raise BrowserError("Expected a batch of single-line segments.")
        self.sequence += 1
        prefix = str(self.sequence)
        markers = [f"{prefix}{i:03d}" for i in range(len(lines) + 1)]
        if len(markers[0]) != MARKER_WIDTH:
            raise BrowserError("Submission sequence exhausted.")
        payload = "\n".join([part for pair in zip(markers, lines) for part in pair] + [markers[-1]])
        if length(payload) > WIRE_LIMIT:
            raise BrowserError("Framed submission exceeds the Google Translate field budget.")
        return payload, markers

    def _check(self):
        page = self.page
        url = urlsplit(page.url)
        if url.hostname != "translate.google.com" or url.path.startswith("/sorry"):
            raise BrowserError(f"Google redirected to {url.hostname}{url.path}. Check login or consent manually.")
        if page.locator('iframe[src*="recaptcha"]:visible').count():
            raise BrowserError("Google requested reCAPTCHA. Stopping.")
        warning = page.get_by_text(re.compile(
            r"^(?:unusual traffic|I.?m not a robot|before you continue to Google|"
            r"sign in to continue|too many requests|daily limit|couldn.t translate|"
            r"translation failed|can.t translate this|file is too large|something went wrong)", re.I)).first
        if warning.is_visible():
            raise BrowserError("Google: " + warning.inner_text()[:180])

    def document(self, upload, download, source, target, ui):
        from playwright.sync_api import Error, TimeoutError
        page = self.page
        self.pair = None
        codes = [site_code(source), site_code(target)]
        selected = page.locator('[role=tab][aria-selected=true]:visible')

        def verify():
            self._check()
            if selected.evaluate_all("els => els.map(el => el.dataset.languageCode)") != codes:
                raise BrowserError("Google selected different document languages.")

        operation = "selecting the document"
        try:
            with ui.stage("Selecting document"):
                query = urlencode(dict(sl=codes[0], tl=codes[1], hl="en", op="docs"))
                response = page.goto("https://translate.google.com/?" + query, wait_until="load")
                if not response or not response.ok:
                    raise BrowserError("Google Translate document page unavailable.")
                self._check()
                choose = page.get_by_role("button", name="Browse your files", exact=True)
                choose.wait_for()
                verify()
                ready = page.get_by_role("button", name="Download translation", exact=True)
                with page.expect_file_chooser() as picker:
                    choose.click()
                picker.value.set_files(upload)
                page.get_by_text(upload.name, exact=True).first.wait_for()
                translate = page.get_by_role("button", name="Translate", exact=True)
                translate.wait_for()
                verify()
                if ready.is_visible() or download.exists():
                    raise BrowserError("Unexpected pre-existing document result.")
            operation = "translating the document"
            with ui.stage("Translating one document"):
                translate.click()
                ready.wait_for()
                translate.wait_for(state="hidden")
                verify()
            operation = "downloading the translation"
            with ui.stage("Downloading translation"):
                with page.expect_download() as event:
                    ready.click()
                item = event.value
                item.save_as(download)
                if item.failure() or not download.is_file():
                    raise BrowserError("Document download did not complete.")
        except TimeoutError as exc:
            if not page.is_closed():
                self._check()
            raise BrowserError(f"Google Translate timed out while {operation}.") from exc
        except Error as exc:
            raise BrowserError(f"Google Translate failed while {operation}: browser or UI error.") from exc

    def translate(self, lines, source, target):
        from playwright.sync_api import Error, TimeoutError
        page = self.page
        text, markers = self._submission(lines)
        operation = "opening the translation page"
        try:
            box = page.locator("textarea:visible")
            region = page.get_by_role("region", name="Translation results")
            copy = region.get_by_role("button", name="Copy translation")
            if self.pair != (source, target):
                query = urlencode(dict(sl=site_code(source), tl=site_code(target),
                                       op="translate", hl="en"))
                response = page.goto("https://translate.google.com/?" + query, wait_until="load")
                if not response or not response.ok:
                    raise BrowserError(f"Google Translate: HTTP {response.status if response else 'no response'}")
                self._check()
                box.wait_for()
                selected = page.locator('[role=tab][aria-selected=true]:visible')
                codes = selected.evaluate_all("els => els.map(el => el.dataset.languageCode)")
                if [site_code(c) for c in codes] != [site_code(source), site_code(target)]:
                    raise BrowserError(f"Google selected different languages: {codes}.")
                self.pair = (source, target)
            else:
                operation = "clearing the previous result"
                page.get_by_role("button", name="Clear source text").click()
                copy.wait_for(state="hidden")
                if box.input_value():
                    raise BrowserError("Previous translation was not cleared.")
            operation = "submitting text"
            box.fill(text)
            if box.input_value() != text:
                raise BrowserError("Google Translate truncated the source text.")
            operation = "waiting for the current result and Copy translation control"
            copy.wait_for()
            self._check()
            lang = site_code(target)
            result = region.locator(f'span[lang="{lang}"]:visible').first.inner_text()
            if box.input_value() != text:
                raise BrowserError("Source field changed while waiting for the result.")
            rows = result.splitlines()
            if len(rows) != 2 * len(lines) + 1:
                raise BrowserError(f"Incomplete result: expected {2 * len(lines) + 1} framed lines, "
                                   f"received {len(rows)}.")
            for index, (expected, actual) in enumerate(zip(markers, rows[::2], strict=True), 1):
                if actual != expected:
                    raise BrowserError(f"Stale or reordered result at boundary {index}.")
            values = rows[1::2]
            for index, value in enumerate(values, 1):
                if not value.strip() or str(self.sequence) in value:
                    raise BrowserError(f"Empty or contaminated response at segment {index}.")
            return values
        except TimeoutError as exc:
            if not page.is_closed():
                self._check()
                alerts = page.locator('[role=alert]:visible, [role=dialog]:visible').all_inner_texts()
                if alerts:
                    raise BrowserError("Google: " + " ".join(alerts)[:200]) from exc
            raise BrowserError(f"Google Translate timed out while {operation}.") from exc
        except Error as exc:
            reason = re.search(r"net::ERR_[A-Z_]+", str(exc))
            raise BrowserError(f"Google Translate failed while {operation}: "
                               f"{reason[0] if reason else 'browser or UI error'}.") from exc
