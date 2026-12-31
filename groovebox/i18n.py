"""Translations. Each `locales/<code>.json` is one language, and nothing else is
needed to add one: the screen and the web panel list whatever files are there.
"""

import json
import unicodedata
from pathlib import Path

_FOLDER = Path(__file__).with_name("locales")
FALLBACK = "en"


def _load():
    tables = {}
    for path in sorted(_FOLDER.glob("*.json")):
        with open(path, encoding="utf-8") as source:
            tables[path.stem] = json.load(source)
    return tables


TABLES = _load()


def languages():
    """[(code, name in its own language)]"""
    return [(code, table["language_name"]) for code, table in TABLES.items()]


def system_language(environment):
    for name in ("LC_ALL", "LC_MESSAGES", "LANG"):
        code = environment.get(name, "")[:2].lower()
        if code in TABLES:
            return code
    return FALLBACK


def translate(code, key, **values):
    text = TABLES.get(code, {}).get(key) or TABLES[FALLBACK].get(key) or key
    return text.format(**values) if values else text


def plain(text):
    """ASCII for displays without accents, such as the one on the controller."""
    text = unicodedata.normalize("NFKD", text)
    return "".join(c for c in text if " " <= c <= "~")
