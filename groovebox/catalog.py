"""Every instrument the app offers, grouped by family.

An instrument id is `<font>:<bank>:<program>` for a SoundFont preset, or
`sample:<file>` / `slices:<file>` for a recording made with the microphone.
"""

import json

from . import paths

# Font key -> file name. "tim" ships with the system image and is the fallback.
_FILES = {
    "ms": paths.FONTS / "MuseScore_General.sf2",
    "gu": paths.FONTS / "GeneralUser-GS.sf2",
}
_FALLBACK = ("tim", "/usr/share/sounds/sf2/TimGM6mb.sf2")

# Family -> General MIDI programs that belong to it, in the order shown.
FAMILIES = {
    "drums": (),
    "bass": range(32, 40),
    "guitar": (*range(24, 32), 104, 105, 106, 107),
    "keys": range(0, 8),
    "organ": range(16, 24),
    "strings": (*range(40, 47), 48, 49, 50, 51, 110),
    "brass": range(56, 64),
    "winds": (*range(64, 80), 109, 111),
    "lead": range(80, 88),
    "pad": range(88, 104),
    "voice": (52, 53, 54),
    "mallets": (*range(8, 16), 108, 112, 114),
    "percussion": (47, 55, 113, *range(115, 120)),
    "fx": range(120, 128),
    "samples": (),
}
_FAMILY_OF = {program: family for family, programs in FAMILIES.items() for program in programs}

# Presets that need an expression controller the keyboard does not send, mono
# duplicates, and copies of the drum kits under other bank numbers.
_SKIP = {"ms": {17, 18, 21, 26, 31, 41, 51}, "gu": {1, 120}, "tim": set()}

# Drum pads in the order of the controller: bank A is 1-8 and bank B is 9-16.
PADS = [
    (36, "kick"), (38, "snare"), (42, "closed_hat"), (46, "open_hat"),
    (39, "clap"), (37, "rim"), (45, "low_tom"), (49, "crash"),
    (50, "high_tom"), (47, "mid_tom"), (51, "ride"), (44, "pedal_hat"),
    (54, "tambourine"), (56, "cowbell"), (70, "maracas"), (75, "claves"),
]


def FONT_FILES():
    """{key: path} of the SoundFonts present on this device."""
    found = {key: str(path) for key, path in _FILES.items() if path.is_file()}
    return found or dict([_FALLBACK])


def is_kit(instrument_id):
    """Whether each key is a different sound, as in a drum kit."""
    parts = instrument_id.split(":")
    return parts[0] == "slices" or (len(parts) == 3 and parts[1] == "128")


def lanes(instrument_id):
    """[(key, label)] of the 16 pads for a kit."""
    if instrument_id.startswith("slices:"):
        return [(36 + n, str(n + 1)) for n in range(16)]
    return PADS


def sample_font(name):
    """The SoundFont generated for the sample file `name`."""
    return paths.DATA / "samples" / f".{name}.sf2"


def resolve_instrument(instrument_id, fonts):
    """(font key or path, bank, program), using another font if that one is missing."""
    kind, _, rest = instrument_id.partition(":")
    if kind in ("sample", "slices"):
        path = sample_font(rest)
        if paths.resolve("samples", rest) and path.is_file():
            return path, 0, 0 if kind == "sample" else 1
        return resolve_instrument("gu:0:0", fonts)
    if not fonts:
        return None
    try:
        bank, program = (int(part) for part in rest.split(":"))
    except ValueError:
        kind, bank, program = "", 0, 0
    if kind in fonts:
        return kind, bank, program
    if bank == 128:  # only the standard kits exist everywhere
        return next(iter(fonts)), 128, program if program in (0, 8, 16, 24, 25, 32, 40, 48) else 0
    return next(iter(fonts)), 0, program


class Catalog:
    """Instruments by family. SoundFont contents are cached between runs."""

    def __init__(self):
        self._cache = paths.CONFIG / "presets.json"
        self.families = {family: [] for family in FAMILIES}
        self.names = {}
        fonts = FONT_FILES()
        for key, presets in self._read(fonts).items():
            for bank, program, name in presets:
                if bank in _SKIP[key]:
                    continue
                family = "drums" if bank == 128 else _FAMILY_OF.get(program, "fx")
                self._add(family, f"{key}:{bank}:{program}", name)
        for family, programs in FAMILIES.items():
            order = {program: n for n, program in enumerate(programs)}
            self.families[family].sort(key=lambda i: (
                order.get(int(i["id"].split(":")[2]), 999), i["id"].startswith("gu"),
                int(i["id"].split(":")[1])))
        self.refresh_samples()

    def _add(self, family, identifier, name):
        self.families[family].append({"id": identifier, "name": name, "family": family})
        self.names[identifier] = name

    def _read(self, fonts):
        from .fluid import presets_in

        stamp = {key: paths.Path(path).stat().st_size for key, path in fonts.items()}
        try:
            cached = json.loads(self._cache.read_text())
            if cached["stamp"] == stamp:
                return cached["presets"]
        except (OSError, ValueError, KeyError):
            pass
        presets = {key: presets_in(path) for key, path in fonts.items()}
        paths.write_atomic(self._cache, json.dumps({"stamp": stamp, "presets": presets}))
        return presets

    def refresh_samples(self):
        self.families["samples"] = []
        for file in paths.listing("samples"):
            stem = file["name"][:-4]
            self._add("samples", f"sample:{file['name']}", stem)
            self._add("samples", f"slices:{file['name']}", f"{stem} /16")

    def name(self, identifier):
        return self.names.get(identifier) or identifier.partition(":")[2]

    def find(self, identifier):
        """(family, position) of an instrument, or the first one if it is gone."""
        for family, items in self.families.items():
            for position, item in enumerate(items):
                if item["id"] == identifier:
                    return family, position
        return "drums", 0
