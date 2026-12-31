"""Updates from the project's GitHub releases.

A release is unpacked into its own folder under `VERSIONS`, never over the code that is
running or over a git checkout. `launch` then hands the process to the newest version, both
when the app starts and when the user accepts a restart.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import __version__, paths

LATEST_URL = "https://api.github.com/repos/nikolmedo/lapis-groovebox/releases/latest"
VERSIONS = paths.DATA / "versions"
CHECK_EVERY = 24 * 3600
RETRY_AFTER = 1800  # after a failed check
MAX_BYTES = 20_000_000
MAX_STARTS = 3  # starts without drawing anything before a version is given up
_STARTS = ".starts"  # file in a version's folder that counts them

IDLE, CHECKING, DOWNLOADING, CURRENT, READY, FAILED, OFF = (
    "idle", "checking", "downloading", "current", "ready", "failed", "off")


def parse(text):
    """"v1.2.3" -> (1, 2, 3), or None if it is not a version."""
    m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", text)
    return tuple(map(int, m.groups())) if m else None


# --- Installed versions ---------------------------------------------------

def _starts(folder):
    try:
        return int((folder / _STARTS).read_text())
    except (OSError, ValueError):
        return 0


def newest():
    """Folder of the newest installed version later than this one, or None."""
    try:
        found = [(parse(f.name), f) for f in VERSIONS.iterdir()]
    except OSError:
        return None
    found = [(v, f) for v, f in found
             if v and v > parse(__version__) and _starts(f) < MAX_STARTS]
    return max(found)[1] if found else None


def launch():
    """Replace this process with the newest version. Returns only if there is none."""
    if folder := newest():
        try:
            (folder / _STARTS).write_text(str(_starts(folder) + 1))
            os.chdir(folder)
            print(f"starting version {folder.name}", flush=True)
            os.execv(sys.executable, [sys.executable, "-u", "-m", "groovebox", *sys.argv[1:]])
        except OSError as e:
            print("updates:", e, flush=True)


def confirm():
    """This version works: forget its failed starts."""
    try:
        (Path(__file__).parents[1] / _STARTS).unlink(missing_ok=True)
    except OSError as e:
        print("updates:", e, flush=True)


def _clean():
    """Delete older versions and unfinished downloads."""
    if VERSIONS.is_dir():
        for folder in VERSIONS.iterdir():
            if (parse(folder.name) or (0,)) < parse(__version__):
                shutil.rmtree(folder, ignore_errors=True)


# --- Downloads ------------------------------------------------------------

def _get(url):
    request = urllib.request.Request(url, headers={"User-Agent": "lapis-groovebox"})
    with urllib.request.urlopen(request, timeout=30) as response:
        data = response.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise RuntimeError("the download is too big")
    return data


def find_latest():
    """(version, asset) of the latest release, or None if there are no releases."""
    try:
        release = json.loads(_get(LATEST_URL))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise
    version = parse(release["tag_name"])
    if not version:
        raise RuntimeError(f"unexpected release tag {release['tag_name']!r}")
    name = "lapis-groovebox-{}.{}.{}.tar.gz".format(*version)
    for asset in release["assets"]:
        if asset["name"] == name:
            return version, asset
    raise RuntimeError(f"the release has no {name}")


def install(version, asset):
    """Download, verify and try out a release, then put it in place."""
    name = "{}.{}.{}".format(*version)
    data = _get(asset["browser_download_url"])
    if asset.get("digest") != "sha256:" + hashlib.sha256(data).hexdigest():
        raise RuntimeError("the download does not match its checksum")
    VERSIONS.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".new-", dir=VERSIONS) as temp:
        package = Path(temp, "package.tar.gz")
        package.write_bytes(data)
        with tarfile.open(package) as tar:
            tar.extractall(temp, filter="data")
        folder = Path(temp, f"lapis-groovebox-{name}")
        done = subprocess.run([sys.executable, "-m", "groovebox", "--version"], cwd=folder,
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
        if done.returncode or done.stdout.strip() != name:
            raise RuntimeError(f"version {name} does not run: "
                               + (done.stderr or done.stdout).strip()[-200:])
        folder.rename(VERSIONS / name)


# --- Background checks ----------------------------------------------------

class Updater:
    """Checks at start and once a day, only while the window is on display.

    `changed()` is called with each new state.
    """

    def __init__(self, visible, changed=lambda: None, enabled=True):
        self._visible, self._changed = visible, changed
        self._now = threading.Event()
        self._state = IDLE if enabled else OFF
        self.version = ""  # the one that is ready
        self.prompt = False  # ask the user to restart
        if enabled:
            threading.Thread(target=self._watch, daemon=True).start()

    @property
    def state(self):
        return self._state

    @state.setter
    def state(self, value):
        self._state = value
        self._changed()

    def check(self):
        if self.state not in (CHECKING, DOWNLOADING, OFF):
            self.state = CHECKING
            self._now.set()

    def _watch(self):
        _clean()
        due = 0.0
        while True:
            self._visible.wait()
            if self._now.is_set() or time.time() >= due:
                self._now.clear()
                self.update()
                due = time.time() + (RETRY_AFTER if self.state == FAILED else CHECK_EVERY)
            self._now.wait(1)

    def update(self):
        """Look for a new version and install it, ready for the next start."""
        self.state = CHECKING
        problem = ""
        try:
            found = find_latest()
            if found and found[0] > parse(__version__):
                folder = VERSIONS / "{}.{}.{}".format(*found[0])
                if not folder.is_dir():
                    self.state = DOWNLOADING
                    install(*found)
                    print("updates: installed", folder.name, flush=True)
                elif _starts(folder) >= MAX_STARTS:
                    problem = f"version {folder.name} could not start; waiting for a later one"
        except Exception as e:  # the app must stay alive
            problem = str(e) or type(e).__name__
        if problem:
            print("updates:", problem, flush=True)
        # A version installed earlier can be opened even if this check failed.
        if folder := newest():
            self.version, self.prompt, self.state = folder.name, True, READY
        else:
            self.state = FAILED if problem else CURRENT
