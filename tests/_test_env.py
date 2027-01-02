"""Isolate the user environment before test modules import application code."""

import os
from pathlib import Path
import tempfile


def _temporary_directory(real_home):
    candidates = [os.environ.get(name) for name in ("TMPDIR", "TEMP", "TMP")]
    if os.name == "nt":
        # The default Windows temp directory is usually inside the user profile.
        candidates.extend(os.environ.get(name) for name in ("ProgramData", "PUBLIC"))
        if os.environ.get("SystemRoot"):
            candidates.append(Path(os.environ["SystemRoot"]) / "Temp")
    else:
        candidates.extend(("/tmp", "/var/tmp"))

    for candidate in filter(None, candidates):
        try:
            folder = Path(candidate)
            if folder.is_absolute():
                folder = folder.resolve()
                if not folder.is_relative_to(real_home):
                    return tempfile.TemporaryDirectory(prefix="quebee-tests-", dir=folder)
        except OSError:
            continue
    raise RuntimeError("No writable temporary directory outside the user home")


_inherited_home = os.environ.get("_QUEBEE_TEST_REAL_HOME")
REAL_HOME = Path(_inherited_home).resolve() if _inherited_home else Path.home().resolve()

# Child processes inherit this environment, including any fixture overrides.
if not _inherited_home:
    _temporary = _temporary_directory(REAL_HOME)
    root = Path(_temporary.name)
    home = root / "home"
    home.mkdir()
    for name in list(os.environ):
        if name.startswith(("ORCHESTRATION_", "QUEBEE_")) or name in (
            "CLAUDE_CONFIG_DIR", "CLAUDE_PLUGIN_ROOT", "CLAUDE_PROJECT_DIR", "CODEX_HOME",
            "CODEX_POOL_CONFIG", "GEMINI_DAEMON_DIR", "GIT_CONFIG_GLOBAL",
        ):
            del os.environ[name]
    os.environ.update(
        _QUEBEE_TEST_REAL_HOME=str(REAL_HOME),
        HOME=str(home), USERPROFILE=str(home),
        APPDATA=str(root / "AppData" / "Roaming"), LOCALAPPDATA=str(root / "AppData" / "Local"),
        XDG_CONFIG_HOME=str(root / "config"), XDG_CACHE_HOME=str(root / "cache"), XDG_STATE_HOME=str(root / "state"),
        TMPDIR=str(root), TEMP=str(root), TMP=str(root),
    )
    if os.name == "nt":
        os.environ.update(HOMEDRIVE=home.drive, HOMEPATH=str(home)[len(home.drive):])
    tempfile.tempdir = str(root)
