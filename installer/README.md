# Building TRANS Setup

The end user needs Windows 10/11 x64 and Google Chrome, not a Python
installation. The installer is per-user, does not request elevation and
does not change machine PATH or execution policy.

## Build

On a Windows x64 build machine, install CPython 3.13 x64 with pip, Visual
Studio 2022 C++ x64 build tools with a Windows SDK, and the authenticated
GitHub CLI. From the repository root:

```powershell
py -3.13 -B installer\build.py
```

The script verifies pinned SHA-256 digests for the Python.org embedded
runtime and the portable Inno Setup compiler, stages dependencies under
`build/windows/payload`, compiles the small console launcher and creates
`dist/TRANS-Setup.exe`. Build tools and Chrome are not included in the
installer. The build resolves the dependency ranges in `requirements.txt`;
different builds are not guaranteed to be identical. The private runtime
and dependencies are updated by rebuilding and reinstalling TRANS.

## Verification and release

The [Windows installer workflow](https://github.com/David-Abravanel/TRANS/actions/workflows/windows-installer.yml)
builds on `main` and manual runs. It checks the Playwright driver and a
background Chrome session on the Windows runner without submitting documents.
The clean setup job uses a disposable Windows Server Core container with
networking off, no preinstalled Python commands, and no initial Chrome.
Only after verifying refusal without Chrome does it copy the runner's Chrome
into the container. The smoke test checks installation, reinstallation,
user PATH, the native CLI, Hebrew help and removal. Never run `smoke.ps1`
against a real user's registry.

The container is not a Windows 10/11 graphical desktop. Before tagging a
release, also test the interactive installer in a clean Windows x64 VM:

1. Confirm there is no Python or TRANS. With Chrome absent, check the
   download offer and cancel it. No installation should remain.
2. Install Chrome, double-click Setup as a normal user, and check the
   success message. In a new Command Prompt, run `where trans`,
   `trans --version` and `trans --help --help-lang he`.
3. With permission to upload a non-sensitive document, translate it and
   check the output. Check that Chrome has no visible TRANS window.
4. Reinstall, then uninstall from Windows Settings. Confirm the private
   runtime and added PATH entry are gone, unrelated PATH entries are intact
   and Chrome and the documents remain.

An ordinary branch push never publishes a release. After the desktop check,
push the matching `v<CLI version>` tag. The tag workflow checks the version,
reruns automation and publishes only the checked artifact and `SHA256SUMS.txt`.
Hyphenated versions such as `v1.0.0-rc.1` are marked as prereleases. The
current setup is unsigned.
