import contextlib
import hashlib
import io
import json
import tarfile
import tempfile
import threading
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from groovebox import __version__, updates
from groovebox.app import Refused
from groovebox.screen import Screen, small
from tools.bump import bump

from .support import silent_app

ROOT = Path(__file__).parents[1]


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.versions = self.folder / "data/versions"
        self.log = io.StringIO()
        for context in (mock.patch.object(updates, "VERSIONS", self.versions),
                        mock.patch.object(updates, "__version__", "1.0.0"),
                        mock.patch.object(updates, "LATEST_URL", (self.folder / "latest").as_uri()),
                        contextlib.redirect_stdout(self.log)):
            context.__enter__()
            self.addCleanup(context.__exit__, None, None, None)
        self.updater = updates.Updater(threading.Event(), enabled=False)

    def publish(self, version, inside=None, digest=None):
        """A release made from this code, served from files."""
        def tag(info):
            return None if "__pycache__" in info.name else info

        number = (inside or version).encode()
        name = f"lapis-groovebox-{version}"
        package = self.folder / f"{name}.tar.gz"
        with tarfile.open(package, "w:gz") as tar:
            for file in (ROOT / "groovebox").rglob("*"):
                if file.name != "VERSION" and file.is_file():
                    tar.add(file, f"{name}/{file.relative_to(ROOT)}", filter=tag)
            info = tarfile.TarInfo(f"{name}/groovebox/VERSION")
            info.size = len(number)
            tar.addfile(info, io.BytesIO(number))
        digest = digest or hashlib.sha256(package.read_bytes()).hexdigest()
        (self.folder / "latest").write_text(json.dumps({"tag_name": f"v{version}", "assets": [
            {"name": package.name, "digest": f"sha256:{digest}",
             "browser_download_url": package.as_uri()}]}))

    def installed(self):
        return sorted(f.name for f in self.versions.iterdir()) if self.versions.exists() else []


class Updating(Base):
    def test_new_release_is_installed_and_offered(self):
        self.publish("99.0.0")
        self.updater.update()
        self.assertEqual((self.updater.state, self.updater.version, self.updater.prompt),
                         (updates.READY, "99.0.0", True), self.log.getvalue())
        self.assertEqual(self.installed(), ["99.0.0"])

    def test_same_or_older_release_is_ignored(self):
        for version in ("1.0.0", "0.0.1"):
            self.publish(version)
            self.updater.update()
            self.assertEqual((self.updater.state, self.updater.prompt), (updates.CURRENT, False))
        self.assertEqual(self.installed(), [])

    def test_bad_packages_are_rejected(self):
        for wrong in ({"digest": "0" * 64}, {"inside": "98.0.0"}):
            self.publish("99.0.0", **wrong)
            self.updater.update()
            self.assertEqual((self.updater.state, self.updater.prompt), (updates.FAILED, False))
            self.assertEqual(self.installed(), [])

    def test_no_releases_yet(self):
        error = urllib.error.HTTPError("", 404, "", {}, None)
        with mock.patch.object(updates, "_get", side_effect=error):
            self.updater.update()
        self.assertEqual(self.updater.state, updates.CURRENT)

    def test_no_connection(self):
        with mock.patch.object(updates, "_get", side_effect=OSError("offline")):
            self.updater.update()
            self.assertEqual(self.updater.state, updates.FAILED)
            (self.versions / "99.0.0").mkdir(parents=True)  # installed before
            self.updater.update()
            self.assertEqual(self.updater.state, updates.READY)


class Starting(Base):
    def install(self, *names):
        for name in names:
            (self.versions / name).mkdir(parents=True)

    def test_opens_the_newest_version(self):
        self.install("0.0.1", "99.9.0", "99.10.0", ".new-x")
        with mock.patch("os.execv") as execv, mock.patch("os.chdir") as chdir:
            updates.launch()
        chdir.assert_called_once_with(self.versions / "99.10.0")
        execv.assert_called_once()

    def test_a_version_that_never_draws_is_given_up(self):
        self.install("99.0.0")
        with mock.patch("os.execv") as execv, mock.patch("os.chdir"):
            for _ in range(updates.MAX_STARTS + 2):
                updates.launch()
        self.assertEqual(execv.call_count, updates.MAX_STARTS)
        self.publish("99.0.0")
        self.updater.update()
        self.assertEqual(self.updater.state, updates.FAILED)

    def test_nothing_installed(self):
        with mock.patch("os.execv") as execv:
            updates.launch()
        execv.assert_not_called()

    def test_cleaning_keeps_later_versions(self):
        self.install("0.0.1", "99.0.0", ".new-x")
        updates._clean()
        self.assertEqual(self.installed(), ["99.0.0"])


class Versions(unittest.TestCase):
    def test_bump(self):
        self.assertEqual([bump("v1.2.3", p) for p in ("patch", "minor", "major")],
                         ["1.2.4", "1.3.0", "2.0.0"])

    def test_parse(self):
        self.assertEqual(updates.parse("v1.20.3"), (1, 20, 3))
        self.assertIsNone(updates.parse("v1.2-beta"))
        self.assertIsNotNone(updates.parse(__version__))


class Asking(unittest.TestCase):
    def setUp(self):
        self.app = silent_app()
        self.addCleanup(self.app.close)
        self.screen = Screen(self.app)
        self.screen._input_at = -100
        updater = self.app.updater
        updater.version, updater.prompt, updater.state = "9.0.0", True, updates.READY

    def ask(self):
        """Show the question for long enough to answer it."""
        self.assertTrue(self.screen.ask())
        self.screen.asked_at -= 5

    def test_accepting_restarts(self):
        self.assertTrue(self.screen.ask())
        self.screen.input("a")  # too soon: meant for what was there before
        self.assertFalse(self.app.restart.is_set())
        self.ask()
        self.screen.input("a")
        self.assertTrue(self.app.restart.is_set())

    def test_the_controller_can_accept(self):
        self.ask()
        self.app.do("push")
        self.screen.controller()
        self.assertTrue(self.app.restart.is_set())

    def test_later_neither_restarts_nor_plays(self):
        for name in ("b", "button"):
            self.app.updater.prompt = True
            self.screen._input_at = -100
            self.ask()
            self.screen.input(name)
            self.assertFalse(self.screen.ask())
        self.assertFalse(self.app.restart.is_set() or self.app.engine.playing)

    def test_music_is_never_interrupted(self):
        self.app.do("play")
        self.assertFalse(self.screen.ask())
        with self.assertRaises(Refused):
            self.app.do("update")
        self.app.do("stop")
        self.assertTrue(self.screen.ask())

    def test_every_state_fits_and_draws(self):
        self.screen.go(6)
        for language in ("en", "es"):
            self.app.do("language", code=language)
            for state in ("idle", "checking", "downloading", "current", "ready", "failed", "off"):
                self.app.updater.state = state
                self.assertLess(small.width(self.app.update_text), 130)
                self.assertEqual(len(self.screen.draw()), 12000)
