# TRANS 1.0.0-rc.2

Translate a file from PowerShell or Command Prompt using the **Google Translate
website**. TRANS uploads one whole document, runs Chrome in the background
and checks the result before saving it next to the original.

```powershell
trans "My Movie.srt" --to he
# Output: My Movie-TRANS-he.srt
```

**Windows only · Experimental · Not affiliated with Google.** No API key or
Microsoft Office required. This tool sends complete files to Google. Only
use it for material you have permission to share and translate.

This is a **prerelease**, not the final 1.0.0. Clean Windows 10/11 desktop
acceptance and SmartScreen testing are still pending.

## Supported files

- **SRT and TXT**: uploaded as plain Word documents. Save the same format
  by default or add `--format docx` to keep the actual Word download.
- **DOCX and PPTX**: direct upload and download. Review tables, notes and
  slide layout after translation.
- **PDF**: direct upload of simple text-only PDFs. No scans, images, forms
  or OCR. Page dimensions are checked, not visual layout.

All five routes are experimental. Maximum upload: **10 MB**. No text-field
fallback. Workbooks are disabled because Google changed formulas in testing.

## Install and run

### Windows 10/11 x64 installer

1. Open [Releases](https://github.com/David-Abravanel/TRANS/releases) and
   choose **TRANS-Setup.exe** under Assets, not the source ZIP.
2. Double-click the installer and choose **Install**. It checks for
   [Google Chrome](https://www.google.com/chrome/) in its standard Windows
   location. If missing, it offers to open Google's download page. Finish
   installing Chrome and run TRANS Setup again.
3. Open a **new** Command Prompt or Windows Terminal and type `trans --help`.
   For example, `trans "C:\Movies\My Movie.srt" --to he` translates one file.

No separate Python, pipx, administrator access or PowerShell installation
commands are needed for this option. The installer includes private Python,
checks the runtime and `trans --version`, and adds only the TRANS `bin`
directory to your user PATH. It never installs Chrome or changes its settings.
Translations require internet access. This is a command-line tool, not a GUI.

The installer is **not code-signed**. Windows may show a publisher warning.
Download only from this repository and compare the SHA-256 with `SHA256SUMS.txt`
when verifying a release. Do not disable Windows security controls.

To update, close TRANS and run the new installer. To remove it, go to
**Settings → Apps → Installed apps → TRANS → Uninstall**. This leaves Chrome,
your documents and other Python installations alone. If you previously
installed a different copy with pipx, uninstall that copy separately to avoid
two `trans` commands. See [Windows build and verification](installer/README.md).

### Alternative: install the `trans` command with pipx

Both source installation methods below require
[Python 3.12 for Windows](https://www.python.org/downloads/windows/) with the
`py` launcher and Google Chrome. They do not install Chrome.

In PowerShell, run:

```powershell
py -3.12 -m pip install --user pipx
py -3.12 -m pipx ensurepath
py -3.12 -m pipx install https://github.com/David-Abravanel/TRANS/archive/refs/heads/main.zip
```

`pipx` installs TRANS in an isolated environment. `ensurepath` can update
your user PATH. Open a new terminal, then check:

```powershell
trans --version
trans --help
trans --help --help-lang he
trans --languages
trans --formats --details
```

To update, repeat the `pipx install` command with `--force`. To remove:
`py -3.12 -m pipx uninstall trans-document-cli`. If `trans` runs a different
command, check `Get-Command trans -All` for a naming conflict.

### Alternative: download and install locally without changing PATH

[Download the ZIP](https://github.com/David-Abravanel/TRANS/archive/refs/heads/main.zip),
extract it, open PowerShell in the directory containing `pyproject.toml`, and run:

```powershell
.\install.ps1
.\.venv\Scripts\trans.exe --help
.\.venv\Scripts\trans.exe "My Movie.srt" --to he
```

If PowerShell blocks the script, the equivalent commands are
`py -3.12 -m venv .venv` and `.\.venv\Scripts\python.exe -m pip install .`.
No execution-policy change is necessary. Rerun the installer after updating
the source. Delete the local `.venv` to uninstall this copy.

## Examples

```powershell
trans "D:\Movies\Movie.srt" --to he
trans "D:\Movies\Movie.srt" --from zh-TW --to he
trans "D:\Movies\Movie.srt" --to he --format docx
trans "D:\Movies" --recursive --from en --to he
trans notes.txt --from he --to en --format docx -o English.docx
trans Report.docx --from en --to he --verbose
```

**Privacy:** the document route uploads the **entire** file (including metadata
and embedded content for native files, and all lines, URLs, tags and identifiers for
SRT and TXT). Do not translate private documents, operational
logs, repositories or settings containing secrets. Technical string recognition
is heuristic, not a privacy filter. Use dedicated folders. Review Google's terms
and limits. There is no automatic network retry loop or challenge bypass. A consent/login page,
CAPTCHA, timeout or ambiguous website response stops the job. `--timeout` is in
seconds per action, default 45. No cookies, persistent sessions or reports are
saved by TRANS. Verbose diagnostics can contain file paths and error context.

## Single-document route (experimental)

For SRT and TXT, TRANS creates a plain DOCX, one paragraph per line including
separators. No tables, markers or tag substitution. For direct uploads, TRANS uses
the original bytes. Google receives one file of at most 10 MB. There is
no text retry or batch fallback. Chrome runs on a temporary, non-interactive
Windows desktop with a disposable profile, not your personal profile.
TRANS never switches your desktop or falls back to displaying a browser.
This is desktop Chrome, not Chrome's headless mode. Playwright connects over
loopback to that owned process, uses Documents and its file picker, then
saves the **Download translation** event to a new staged file. No Chrome
settings need to be changed. If Windows denies desktop creation, the run fails.

The checker rejects unreadable, unchanged or obviously incomplete results
and looks for target-script text throughout long documents. This is not
linguistic validation; shared scripts, many names and mixed-language material
can cause false positives or negatives. Native output is the untouched download.
TXT and SRT dialogue use Google's returned wording with the original line
endings and encoding. SRT checks cue count, IDs, order, timestamps and line
counts. Only an SRT-to-SRT download that fails parsing on a nonnumeric
cue ID triggers a second, local structural check. There is no second upload
or intermediate save. If Google returns words in place of an ID, TRANS uses
the original ID only at the corresponding header with a unique, unchanged
timestamp and matching paragraph boundaries. A different numeric ID, changed
timing or ambiguous alignment stops publication. This does not rewrite
numbers in dialogue. No language-specific dictionary is used. A TXT or Word
file containing subtitle-like text is still treated as TXT or Word.
**Google can remove or change tags, speaker labels,
numbers and URLs in dialogue.** Use `--format docx` with
SRT or TXT to keep Google's actual file instead of extracting paragraphs.

## Behavior

- Default destination: `Movie-TRANS-he.srt`, beside the input. `--format` selects
  a listed conversion; `-o` sets the path for one file only. Its suffix must match.
  Keep in mind that a custom filename without `-TRANS-` is not auto-excluded.
- Never replaces the source, including detected hard-link aliases. Existing
  outputs fail unless `--overwrite` is given. A fresh file in the destination
  directory is written, reopened and validated, then moved into place. Failures
  never publish partial results. Already completed files remain after interruption.
- Directory runs are sequential, nonrecursive unless `-r` is used. Generated
  `-TRANS-` files, hidden dot files/directories, links, Office locks, `node_modules`,
  logs and unsupported file types are excluded.
  Choose compatible inputs when requesting conversions on a whole directory.
- `--from` bypasses detection. Otherwise TRANS samples up to 2,400 characters
  and 96 fragments per region at the beginning, middle and end of extracted
  text. Subtitle IDs, timings and tags are outside this
  input. Bracketed directions and noisy samples are filtered. Unicode scripts
  and a cached lightweight Lingua classifier provide independent votes weighted
  by confidence and letter count. Longer files need two votes and at least 60%
  of usable weight. Short fragments of one sentence can be classified together.
  Mixed or insufficient evidence prompts for `--from`. `-v` shows window votes
  when voting is used. One source per file; not every language pair is tested.
  Traditional (`zh-TW`) and Simplified (`zh-CN`) Chinese are distinguished
  by common written characters, not the filename. Shared characters alone
  may be ambiguous; specify the source explicitly in that case.
- A protected-only file with no translatable text is copied unchanged for
  same-format output and explicitly reported as a copy, not a translation.
- A single Chrome instance serves the directory. Each input gets a fresh
  document navigation, selection and download. Normal mode shows the language
  pair and a spinner with elapsed time, or static status when redirected.
  Directory progress counts finished files, never estimated Google progress.
  `-q` suppresses routine messages; `-v` includes stages, diagnostics and timings.
- Ctrl+C stops work. Cleanup closes pages through the context, then the browser
  and driver. A Windows kill-on-close Job Object contains the driver and its
  children. A console break can kill Playwright before its own cleanup runs.
  TRANS gives the driver a private temporary directory during startup, restores
  the process environment immediately, and removes that directory after checking
  for surviving owned processes. Power loss or an
  uncatchable forced termination may still leave temporary files. Windows may
  ask whether to terminate the batch launcher after an interrupt.
- Exit codes: `0` success/skips, `1` processing failure, `2` invalid arguments,
  `130` interruption. Browser failures stop the directory run; ordinary file
  errors are reported separately and the next eligible file is processed.

## Hebrew in Windows consoles

The console can have the right Unicode characters but display the first Hebrew
letter on the left. For an interactive Windows console without `TERM_PROGRAM`,
or Windows Terminal (`WT_SESSION`), TRANS wraps logical lines before applying
`python-bidi` to Hebrew runs only. Flags, separators, numbers and English path
components remain in LTR order. Rich applies styles separately. Files, redirected
output, `guide()` strings and translation data stay in logical order.

There is no universal terminal bidi capability probe. If your renderer already
supports RTL and you see double reordering, set `$env:TRANS_BIDI = 'native'`
in that PowerShell session. `'visual'` explicitly opts another Windows TTY into
the workaround. `Remove-Item Env:TRANS_BIDI` restores automatic selection.
TRANS does not change global settings. Without the library, Hebrew stays in
logical order. Fonts, Hebrew combining marks, complex mixed-direction paragraphs
and text copied out of a visually reordered console depend on the host.

## Limits by family

`trans --formats --details` lists actual routes and reasons for exclusions.
Local parsing and export tests do not enable a translation route. TXT and
SRT accept UTF-8 with optional BOM or UTF-16 LE/BE with BOM. SRT requires
three fractional digits and positive durations. No built-in OCR.
Review all critical output. Google can change the website or its limits
without notice. TRANS checks structure and text signals, not translation quality.
