"""Manage only the current user's TRANS bin entry, without rewriting other entries."""
import os
from pathlib import Path
import sys
import winreg


def update(install):
    home = Path(__file__).resolve().parent
    folder = str(home / "bin")
    marker = home / "path-added"
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, "Environment", 0,
                            winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE) as key:
        try:
            old, kind = winreg.QueryValueEx(key, "Path")
            if kind not in (winreg.REG_SZ, winreg.REG_EXPAND_SZ):
                raise ValueError("Unexpected user PATH registry type.")
            missing = False
        except FileNotFoundError:
            old, kind, missing = "", winreg.REG_EXPAND_SZ, True
        parts = old.split(";") if old else []
        if install:
            if ";" in folder:
                raise ValueError("A semicolon in the installation path is not supported.")
            for part in parts:
                if part and Path(os.path.expandvars(part.strip().strip('"'))) == Path(folder):
                    return  # Including paths already present before first install.
            marker.write_text("missing" if missing else "existing", encoding="ascii")
            try:
                winreg.SetValueEx(key, "Path", 0, kind, ";".join([*parts, folder]))
            except OSError:
                marker.unlink(missing_ok=True)
                raise
        elif marker.is_file() and folder in parts:
            parts.remove(folder)
            if not parts and marker.read_text(encoding="ascii") == "missing":
                winreg.DeleteValue(key, "Path")
            else:
                winreg.SetValueEx(key, "Path", 0, kind, ";".join(parts))


if __name__ == "__main__":
    if sys.argv[1:] not in (["add"], ["remove"]):
        raise SystemExit("Expected add or remove")
    update(sys.argv[1] == "add")
