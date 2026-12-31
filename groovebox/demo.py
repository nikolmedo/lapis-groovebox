"""The song shown on first start, so that Play makes music right away."""

from .model import BAR, PPQ, STEP, clean, new_project

_KICK, _SNARE, _HAT, _OPEN, _CLAP, _CRASH = 36, 38, 42, 46, 39, 49


def _drums(kick, snare, bars, crash=False):
    notes = [[bar * BAR + s * STEP, _KICK, 112, STEP] for bar in range(bars) for s in kick]
    notes += [[bar * BAR + s * STEP, _SNARE, 104, STEP] for bar in range(bars) for s in snare]
    notes += [[bar * BAR + s * STEP, _OPEN if s == 14 else _HAT, 88 if s % 4 == 0 else 58, STEP]
              for bar in range(bars) for s in range(0, 16, 2)]
    if crash:
        notes.append([0, _CRASH, 90, STEP])
    return notes


def _chords(chords, rhythm, velocity, length):
    return [[bar * BAR + s * STEP, key, velocity, length]
            for bar, chord in enumerate(chords) for s in rhythm for key in chord]


def project():
    song = new_project("Demo - Lapis Lazuli")
    song.update(bpm=94.0, swing=56)
    drums, bass, guitar, keys, strings, brass, flute, lead = range(8)
    for track, settings in {
            drums: {"volume": 110, "reverb": 8}, bass: {"volume": 104, "reverb": 0},
            guitar: {"volume": 78, "pan": 34, "reverb": 24},
            keys: {"volume": 74, "pan": 88, "reverb": 24},
            strings: {"volume": 62, "reverb": 50, "attack": 20},
            brass: {"volume": 66, "pan": 48, "reverb": 30},
            flute: {"volume": 88, "pan": 74, "reverb": 50},
            lead: {"volume": 52, "cutoff": 48, "reverb": 40, "chorus": 40}}.items():
        song["tracks"][track].update(settings)

    # Am - F - C - G
    roots = (45, 41, 48, 43)
    chords = ((57, 60, 64), (57, 60, 65), (55, 60, 64), (55, 59, 62))
    line = [[bar * BAR + s * STEP, root + step, 104, length]
            for bar, root in enumerate(roots)
            for s, step, length in ((0, 0, 60), (3, 0, 40), (6, 12, 24), (8, 0, 60), (11, 7, 40),
                                    (14, 12, 30))]
    strum = [[bar * BAR + s * STEP + n * 3, key, 84 - n * 4, 30]
             for bar, chord in enumerate(chords) for s in (2, 6, 7, 10, 14)
             for n, key in enumerate((*chord, chord[0] + 12))]
    pads = _chords(chords, (0,), 74, BAR - 6)
    melody = [[round(beat * PPQ), key, 92, round(length * PPQ)] for beat, key, length in (
        (0, 76, 1.4), (1.5, 74, .45), (2, 72, .9), (3, 69, .9), (4, 72, 1.4), (5.5, 74, .45),
        (6, 77, 1.8), (8, 79, 1.4), (9.5, 76, .45), (10, 72, .9), (11, 76, .9), (12, 74, 2.8),
        (15, 71, .8))]
    stabs = _chords(chords, (0, 3), 90, 20)

    intro, verse, chorus, ending = (song["patterns"][n] for n in range(4))
    for pattern in (intro, verse, chorus, ending):
        pattern["bars"] = 4
    intro["notes"][keys] = _chords(chords, (0, 6, 10), 72, 40)
    intro["notes"][strings] = pads
    intro["notes"][drums] = [n for n in _drums((), (), 4) if n[1] == _HAT]
    verse["notes"][drums] = _drums((0, 7, 10), (4, 12), 4, crash=True)
    verse["notes"][bass], verse["notes"][guitar] = line, strum
    verse["notes"][keys] = _chords(chords, (0, 6, 10), 66, 40)
    verse["notes"][flute] = melody
    chorus["notes"][drums] = _drums((0, 3, 8, 10), (4, 12), 4, crash=True)
    chorus["notes"][bass], chorus["notes"][guitar] = [list(n) for n in line], strum
    chorus["notes"][strings] = [[t, k + 12, v, n] for t, k, v, n in pads]
    chorus["notes"][brass] = stabs
    chorus["notes"][lead] = [[t, k - 12, 84, n] for t, k, _, n in melody]
    ending["notes"][keys] = _chords(chords[:1], (0,), 80, BAR * 2)
    ending["notes"][strings] = _chords(chords[:1], (0,), 70, BAR * 2)
    ending["notes"][bass] = [[0, 33, 100, BAR * 2]]
    song["song"] = [[0, 1], [1, 2], [2, 2], [1, 1], [2, 2], [3, 1]]
    return clean(song)  # so that no two patterns share a list
