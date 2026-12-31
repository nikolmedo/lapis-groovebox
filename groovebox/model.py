"""The song data: plain dictionaries that go to JSON unchanged.

Time is measured in ticks, 96 per quarter note. A note is `[tick, key, velocity,
length]`; its tick is relative to the start of its pattern.
"""

import re

PPQ = 96
STEP = PPQ // 4  # a sixteenth note
BAR = PPQ * 4
TRACKS = 8
PATTERNS = 16
MAX_BARS = 8
MAX_NOTES = 4000  # per track and pattern
MAX_SONG = 128
REPEATS = (1, 2, 4, 8)

PARAMS = ("volume", "pan", "cutoff", "resonance", "attack", "release", "reverb", "chorus")
_DEFAULTS = {"volume": 96, "pan": 64, "cutoff": 64, "resonance": 0, "attack": 0,
             "release": 64, "reverb": 16, "chorus": 0}
QUANTIZE = {"off": 1, "1/8": 48, "1/8T": 32, "1/16": 24, "1/16T": 16, "1/32": 12}

_INSTRUMENTS = ("ms:128:0", "ms:0:33", "ms:0:25", "ms:0:0", "ms:0:48", "ms:0:61", "ms:0:73",
                "gu:0:81")
_ID = re.compile(r"(ms|gu|tim):\d{1,3}:\d{1,3}|(sample|slices):[^/\\\0]{1,80}\.wav")


def new_track(instrument):
    return {"instrument": instrument, "mute": False, "solo": False, **_DEFAULTS}


def new_pattern(bars=1):
    return {"bars": bars, "notes": [[] for _ in range(TRACKS)]}


def new_project(name="untitled"):
    return {"version": 1, "name": name, "bpm": 100.0, "swing": 50, "master": 80,
            "tracks": [new_track(i) for i in _INSTRUMENTS],
            "patterns": [new_pattern() for _ in range(PATTERNS)], "song": []}


def clamp(value, low, high, default=None):
    try:
        if isinstance(value, bool):
            raise TypeError
        number = type(low)(value)
    except (TypeError, ValueError, OverflowError):
        return low if default is None else default
    if number != number:  # NaN
        return low if default is None else default
    return max(low, min(high, number))


def valid_instrument(identifier):
    return isinstance(identifier, str) and bool(_ID.fullmatch(identifier))


def clean(data):
    """A complete, in-range project from anything read from a file or the network."""
    if not isinstance(data, dict):
        raise ValueError("not a project")
    project = new_project(str(data.get("name", "untitled"))[:60])
    project["bpm"] = round(clamp(data.get("bpm"), 40.0, 240.0, 100.0), 1)
    project["swing"] = clamp(data.get("swing"), 50, 75)
    project["master"] = clamp(data.get("master"), 0, 100, 80)
    for track, source in zip(project["tracks"], _list(data.get("tracks"))):
        if not isinstance(source, dict):
            continue
        if valid_instrument(source.get("instrument")):
            track["instrument"] = source["instrument"]
        for param in PARAMS:
            track[param] = clamp(source.get(param), 0, 127, _DEFAULTS[param])
        track["mute"], track["solo"] = source.get("mute") is True, source.get("solo") is True
    for pattern, source in zip(project["patterns"], _list(data.get("patterns"))):
        if not isinstance(source, dict):
            continue
        pattern["bars"] = clamp(source.get("bars"), 1, MAX_BARS)
        for index, notes in enumerate(_list(source.get("notes"))[:TRACKS]):
            pattern["notes"][index] = [
                clean_note(n) for n in _list(notes)[:MAX_NOTES]
                if isinstance(n, (list, tuple)) and len(n) == 4]
    for entry in _list(data.get("song"))[:MAX_SONG]:
        if isinstance(entry, (list, tuple)) and len(entry) == 2:
            project["song"].append([clamp(entry[0], 0, PATTERNS - 1), clamp(entry[1], 1, 8)])
    return project


def _list(value):
    return value if isinstance(value, list) else []


def clean_note(note):
    return [clamp(note[0], 0, MAX_BARS * BAR - 1), clamp(note[1], 0, 127, 60),
            clamp(note[2], 1, 127, 100), clamp(note[3], 1, MAX_BARS * BAR, STEP)]


def audible(project, index):
    track = project["tracks"][index]
    if track["mute"]:
        return False
    return track["solo"] or not any(t["solo"] for t in project["tracks"])


def swung(tick, swing):
    """Where a tick sounds: swing delays the second sixteenth of each pair."""
    if swing > 50 and (tick // STEP) % 2:
        return tick + round((swing - 50) / 50 * STEP)
    return tick


def quantized(tick, grid):
    return round(tick / grid) * grid


def pattern_notes(project, pattern_index):
    """[(tick heard, track, note, length heard)] sorted by time, within the pattern's length.

    A length is cut before the next note of the same key, which would otherwise be
    silenced by this one's end.
    """
    pattern = project["patterns"][pattern_index]
    total, swing, found = pattern["bars"] * BAR, project["swing"], []
    for index, notes in enumerate(pattern["notes"]):
        by_key = {}
        for note in notes:
            if note[0] < total:
                by_key.setdefault(note[1], []).append((swung(note[0], swing), note))
        for group in by_key.values():
            group.sort(key=lambda item: item[0])
            for n, (tick, note) in enumerate(group):
                following = group[n + 1][0] if n + 1 < len(group) else group[0][0] + total
                found.append((tick, index, note, max(1, min(note[3], following - tick - 1))))
    found.sort(key=lambda item: item[0])
    return found


def song_order(project, pattern_index=None):
    """Pattern indexes in playing order: one pattern, or the whole song."""
    if pattern_index is not None:
        return [pattern_index]
    return [index for index, repeats in project["song"] for _ in range(repeats)]
