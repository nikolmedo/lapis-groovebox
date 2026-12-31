"""Tests run without a display, a sound card or a controller."""

import os
import tempfile

_folder = tempfile.TemporaryDirectory(prefix="groovebox-tests-")
os.environ["GROOVEBOX_DATA"] = os.path.join(_folder.name, "data")
os.environ["GROOVEBOX_CONFIG"] = os.path.join(_folder.name, "config")
os.environ["LANG"] = "en_US.UTF-8"
