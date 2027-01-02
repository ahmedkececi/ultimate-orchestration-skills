"""Find the user's Quebee configuration directory."""

import os
from pathlib import Path


def config_dir():
    override = os.environ.get("XDG_CONFIG_HOME")
    parent = Path(override).expanduser() if override else Path.home().resolve() / ".config"
    return parent / "quebee"
