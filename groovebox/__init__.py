"""Lapis Groovebox. The version comes from the release's tag: no file here holds it."""

import subprocess
from pathlib import Path


def _version():
    folder = Path(__file__).parent
    try:  # written into the package by the Release workflow
        return (folder / "VERSION").read_text().strip()
    except OSError:
        pass
    try:  # a git checkout: the last release it includes
        done = subprocess.run(["git", "describe", "--tags", "--abbrev=0", "--match", "v[0-9]*"],
                              cwd=folder, capture_output=True, text=True, timeout=5)
        return done.stdout.strip().removeprefix("v") or "0.0.0"
    except (OSError, subprocess.SubprocessError):
        return "0.0.0"


__version__ = _version()
