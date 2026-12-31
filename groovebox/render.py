"""Offline export: audio, separate tracks and standard MIDI files.

Runs as its own process (`python3 -m groovebox.render`, with the job as JSON on
standard input), so a long export never disturbs what is being played.
"""

import ctypes
import json
import os
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

from .catalog import is_kit
from .fluid import RATE, Sampler
from .model import BAR, PPQ, TRACKS, audible, clean, pattern_notes, song_order

FORMATS = ("wav", "mp3", "flac", "mid", "stems")
_CODECS = {".wav": ("-c:a", "pcm_s24le"), ".flac": ("-c:a", "flac"),
           ".mp3": ("-c:a", "libmp3lame", "-q:a", "0")}
_LONGEST_TAIL = 8  # seconds for the last notes and the reverb to fade
_PEAK = 0.89  # -1 dBFS


def timeline(project, order):
    """([(tick, on, track, key, velocity)] in playing order, total ticks)."""
    events, start = [], 0
    for pattern in order:
        for tick, track, note, length in pattern_notes(project, pattern):
            if audible(project, track):
                events.append((start + tick, 1, track, note[1], note[2]))
                events.append((start + tick + length, 0, track, note[1], 0))
        start += project["patterns"][pattern]["bars"] * BAR
    events.sort(key=lambda e: (e[0], e[1]))  # a note ends before the next one starts
    return events, start


def _render_raw(project, order, path, only=None):
    """Write 32-bit float stereo and return the peak level."""
    sampler = Sampler(cores=2)
    try:
        sampler.apply_project(project, live=False)
        events, total = timeline(project, order)
        rate = RATE * 60 / project["bpm"] / PPQ
        block = 4096
        buffer = (ctypes.c_float * (block * 2))()
        peak = position = 0

        def advance(target, out):
            nonlocal position, peak
            while position < target:
                frames = min(block, target - position)
                sampler.render(frames, buffer)
                view = memoryview(buffer).cast("B").cast("f")[:frames * 2]
                peak = max(peak, max(view), -min(view))
                out.write(view)
                position += frames

        with open(path, "wb") as out:
            for tick, on, track, key, velocity in events:
                if only is not None and track != only:
                    continue
                advance(round(tick * rate), out)
                if on:
                    sampler.note_on(track, key, velocity)
                else:
                    sampler.note_off(track, key)
            end = round(total * rate)
            advance(end, out)
            # Stems keep one length, so that they line up in another program.
            while position < end + _LONGEST_TAIL * RATE and (only is not None or sampler.voices):
                advance(position + block, out)
            if only is None:
                advance(position + RATE, out)
        return peak
    finally:
        sampler.close()


def _encode(raw, out, gain, title):
    subprocess.run(
        ["ffmpeg", "-v", "error", "-nostdin", "-y", "-f", "f32le", "-ar", str(RATE), "-ac", "2",
         "-i", raw, "-af", f"volume={gain:.6f}", *_CODECS[Path(out).suffix],
         "-metadata", f"title={title}", "-metadata", "encoder=Lapis Groovebox", str(out)],
        check=True)


def export_audio(project, order, out):
    with tempfile.TemporaryDirectory(dir=Path(out).parent, prefix=".render-") as folder:
        raw = os.path.join(folder, "mix.raw")
        peak = _render_raw(project, order, raw)
        _encode(raw, out, _PEAK / peak if peak else 1, project["name"])


def export_stems(project, order, out):
    """A zip with one file per audible track, all at the same gain."""
    used = [t for t in range(TRACKS) if audible(project, t)
            and any(project["patterns"][p]["notes"][t] for p in order)]
    with tempfile.TemporaryDirectory(dir=Path(out).parent, prefix=".render-") as folder:
        peaks = {t: _render_raw(project, order, os.path.join(folder, f"{t}.raw"), t) for t in used}
        gain = _PEAK / max([*peaks.values(), 0.01])
        with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as archive:
            for track in used:
                file = os.path.join(folder, f"track {track + 1}.wav")
                _encode(os.path.join(folder, f"{track}.raw"), file, gain, project["name"])
                archive.write(file, os.path.basename(file))


def _varlen(number):
    out = [number & 127]
    while number := number >> 7:
        out.append(number & 127 | 128)
    return bytes(reversed(out))


def _midi_track(events):
    data, last = b"", 0
    for tick, message in events:
        data += _varlen(tick - last) + message
        last = tick
    data += b"\0\xff\x2f\0"
    return b"MTrk" + len(data).to_bytes(4, "big") + data


def export_midi(project, order, out):
    events, total = timeline(project, order)
    tempo = round(60_000_000 / project["bpm"]).to_bytes(3, "big")
    name = project["name"].encode()[:100]
    chunks = [_midi_track([(0, b"\xff\x03" + _varlen(len(name)) + name),
                           (0, b"\xff\x58\x04\x04\x02\x18\x08"), (0, b"\xff\x51\x03" + tempo)])]
    for index, track in enumerate(project["tracks"]):
        if not any(e[2] == index for e in events):
            continue
        instrument = track["instrument"]
        channel = 9 if is_kit(instrument) else index
        parts = instrument.split(":")
        program = int(parts[2]) if len(parts) == 3 else 0
        messages = [(0, bytes((0xC0 | channel, program))),
                    (0, bytes((0xB0 | channel, 7, track["volume"]))),
                    (0, bytes((0xB0 | channel, 10, track["pan"])))]
        messages += [(min(tick, total), bytes(((0x90 if on else 0x80) | channel, key, velocity)))
                     for tick, on, owner, key, velocity in events if owner == index]
        chunks.append(_midi_track(messages))
    header = b"MThd" + (6).to_bytes(4, "big") + (1).to_bytes(2, "big")
    header += len(chunks).to_bytes(2, "big") + PPQ.to_bytes(2, "big")
    Path(out).write_bytes(header + b"".join(chunks))


def export(project, order, kind, out):
    """Write to a hidden file first, so a failed export leaves nothing behind."""
    out = Path(out)
    partial = out.with_name(f".partial-{out.name}")
    writer = {"mid": export_midi, "stems": export_stems}.get(kind, export_audio)
    try:
        writer(project, order, partial)
        os.replace(partial, out)
    finally:
        partial.unlink(missing_ok=True)


def main():
    job = json.load(sys.stdin)
    os.nice(5)
    export(clean(job["project"]), job["order"], job["kind"], job["out"])


if __name__ == "__main__":
    main()
