"""Offline installation check. No browser window or Google request."""
from pathlib import Path
import sys

import bidi
import docx
import lingua
import lxml.etree
import psutil
import pypdf
import rich
import win32api
import win32job
import win32process
import win32service
from playwright.sync_api import sync_playwright
from transcli import cli, native_office, native_pdf


if not Path(cli.__file__).resolve().is_relative_to(Path(sys.executable).parent.resolve()):
    raise SystemExit("TRANS was loaded from outside its private runtime.")
with sync_playwright() as playwright:
    if not playwright.chromium:
        raise SystemExit("Playwright driver unavailable.")
print(cli.VERSION)
