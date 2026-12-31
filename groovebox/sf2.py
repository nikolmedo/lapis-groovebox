"""Turn a recording into a SoundFont with two presets.

Program 0 plays it across the keyboard, at its original pitch on middle C.
Program 1 cuts it into 16 equal slices, one per pad.
"""

import struct
import wave

_ROOT, _FIRST_PAD, _SLICES = 60, 36, 16
_START_FINE, _KEY_RANGE, _RELEASE, _INSTRUMENT = 0, 43, 38, 41
_SAMPLE_ID, _SAMPLE_MODES, _SCALE_TUNING, _ROOT_KEY = 53, 54, 56, 58


def _chunk(tag, data):
    return tag + struct.pack("<I", len(data)) + data + b"\0" * (len(data) & 1)


def _list(tag, *chunks):
    return _chunk(b"LIST", tag + b"".join(chunks))


def _name(text):
    return text.encode("ascii", "replace")[:19].ljust(20, b"\0")


def build(wav_path, out_path):
    """`wav_path` must be 16-bit mono."""
    with wave.open(str(wav_path)) as source:
        if source.getnchannels() != 1 or source.getsampwidth() != 2:
            raise ValueError("expected a 16-bit mono file")
        rate, frames = source.getframerate(), source.getnframes()
        audio = source.readframes(frames)
    if frames < _SLICES * 48:
        raise ValueError("recording too short")

    headers = [("full", 0, frames)]
    headers += [(f"slice{n + 1}", frames * n // _SLICES, frames * (n + 1) // _SLICES)
                for n in range(_SLICES)]
    shdr = b"".join(
        _name(name) + struct.pack("<IIIIIBbHH", start, end, start, end, rate, _ROOT, 0, 0, 1)
        for name, start, end in headers) + _name("EOS") + bytes(26)

    # Each zone is a list of (generator, amount); the sample id has to be the last one.
    release = 65536 - 2786  # 0.2 s, in timecents
    zones = [[[(_RELEASE, release), (_SAMPLE_MODES, 0), (_ROOT_KEY, _ROOT), (_SAMPLE_ID, 0)]],
             [[(_KEY_RANGE, (_FIRST_PAD + n) * 0x101), (_RELEASE, 2786), (_SAMPLE_MODES, 0),
               (_SCALE_TUNING, 0), (_ROOT_KEY, _ROOT), (_SAMPLE_ID, n + 1)]
              for n in range(_SLICES)]]
    inst, ibag, igen, bags, generators = b"", b"", b"", 0, 0
    for name, instrument in zip(("full", "slices"), zones):
        inst += _name(name) + struct.pack("<H", bags)
        for zone in instrument:
            ibag += struct.pack("<HH", generators, 0)
            igen += b"".join(struct.pack("<HH", *generator) for generator in zone)
            bags, generators = bags + 1, generators + len(zone)
    inst += _name("EOI") + struct.pack("<H", bags)
    ibag += struct.pack("<HH", generators, 0)

    phdr = b"".join(_name(name) + struct.pack("<HHHIII", program, 0, program, 0, 0, 0)
                    for program, name in enumerate(("full", "slices")))
    phdr += _name("EOP") + struct.pack("<HHHIII", 0, 0, 2, 0, 0, 0)
    pbag = b"".join(struct.pack("<HH", n, 0) for n in range(3))
    pgen = b"".join(struct.pack("<HH", _INSTRUMENT, n) for n in range(2)) + bytes(4)

    body = b"sfbk" + _list(
        b"INFO", _chunk(b"ifil", struct.pack("<HH", 2, 1)), _chunk(b"isng", b"EMU8000\0"),
        _chunk(b"INAM", b"Lapis Groovebox sample\0\0"),
    ) + _list(b"sdta", _chunk(b"smpl", audio + bytes(92))) + _list(
        b"pdta", _chunk(b"phdr", phdr), _chunk(b"pbag", pbag), _chunk(b"pmod", bytes(10)),
        _chunk(b"pgen", pgen), _chunk(b"inst", inst), _chunk(b"ibag", ibag),
        _chunk(b"imod", bytes(10)), _chunk(b"igen", igen + bytes(4)), _chunk(b"shdr", shdr))
    with open(out_path, "wb") as out:
        out.write(_chunk(b"RIFF", body))
