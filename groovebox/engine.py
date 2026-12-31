"""Transport, sequencer and live recording.

A thread hands notes to FluidSynth's own sequencer a little ahead of time, so
their timing follows the audio clock and not Python's. Positions are absolute
ticks since playback started; negative ones are the count-in.
"""

import threading
import time
from collections import deque

from .catalog import is_kit
from .fluid import CLICK_CHANNEL, LIVE, SEQ_SCALE
from .model import BAR, MAX_NOTES, PPQ, STEP, TRACKS, audible, pattern_notes, quantized

_LOOKAHEAD = 0.08  # seconds of notes scheduled in advance
_PERIOD = 0.025
_SEGMENTS = 64


class _Segment:
    """One pass of one pattern."""

    __slots__ = ("start", "length", "pattern", "entry")

    def __init__(self, start, length, pattern, entry=None):
        self.start, self.length, self.pattern, self.entry = start, length, pattern, entry


class Engine:
    def __init__(self, sampler, lock):
        """`lock` guards the project; it must be reentrant and shared with whoever edits it."""
        self.sampler, self.lock = sampler, lock
        self.project = None
        self.pattern = 0  # the one being edited, and played in pattern mode
        self.song_mode = False
        self.loop_song = True
        self.metronome = False
        self.count_in = True
        self.grid = STEP  # recording quantization, in ticks
        self.overdub = True
        self.latency = 0.02  # seconds between a note being rendered and heard
        self.playing = self.recording = False
        self.revision = 0  # grows when recording changes the notes
        self.hits = [(0.0, 0)] * TRACKS  # (time, velocity) of the last note, for meters
        self.on_take = lambda: None  # called before recording first changes a pattern
        self._segments = deque(maxlen=_SEGMENTS)
        self._anchor = (0.0, 0)
        self._held = {}
        self._fresh = {}
        self._take_started = False
        self._cleared = set()
        self._stopping = None
        self._closed = threading.Event()
        self._thread = threading.Thread(target=self._run, name="sequencer", daemon=True)

    def start_thread(self):
        self._thread.start()

    def close(self):
        self.stop()
        self._closed.set()
        if self._thread.is_alive():
            self._thread.join(2)

    # Clock

    def _speed(self):
        """Song ticks per sequencer tick."""
        return self.project["bpm"] / 60 * PPQ / SEQ_SCALE

    def _tick_now(self):
        tick, clock = self._anchor
        return tick + (self.sampler.now() - clock) * self._bpm_speed

    def _clock_at(self, tick):
        base, clock = self._anchor
        return max(0, round(clock + (tick - base) / self._bpm_speed))

    def tempo_changed(self):
        """Keep the position when the project's tempo changes."""
        if self.playing:
            self._anchor = (self._tick_now(), self.sampler.now())
        self._bpm_speed = self._speed()

    # Transport

    def play(self, record=False):
        with self.lock:
            if self.playing:
                if record:
                    self._arm()
                return
            song = self.song_mode and self.project["song"]
            entry = (0, 0) if song else None
            pattern = self.project["song"][0][0] if song else self.pattern
            self._bpm_speed = self._speed()
            start = -BAR if record and self.count_in else 0
            lead = round(0.03 * SEQ_SCALE)
            self._anchor = (float(start), self.sampler.now() + lead)
            self._segments.clear()
            self._segments.append(self._segment(0, pattern, entry))
            self._scheduled = start
            self._stopping = None
            self._fresh.clear()
            self.playing = True
            if record:
                self._arm()
            self._schedule()

    def _segment(self, start, pattern, entry):
        return _Segment(start, self.project["patterns"][pattern]["bars"] * BAR, pattern, entry)

    def _arm(self):
        self.recording, self._take_started = True, False
        self._cleared.clear()

    def stop_recording(self):
        with self.lock:
            self._finish_held()
            self.recording = False

    def stop(self):
        with self.lock:
            if not self.playing:
                return
            self._finish_held()
            self.playing = self.recording = False
            self.sampler.unschedule()
            for channel in (*range(TRACKS), CLICK_CHANNEL):
                self.sampler.release(channel)

    def position(self):
        """(segment, tick inside it) being heard now, or (None, tick) in the count-in."""
        if not self.playing:
            return None, 0
        return self._locate(self._tick_now() - self.latency * SEQ_SCALE * self._bpm_speed)

    def _locate(self, tick):
        if tick < 0:
            return None, tick
        for segment in reversed(self._segments):
            if segment.start <= tick:
                return segment, tick - segment.start
        return self._segments[0], 0

    # Sequencer

    def _run(self):
        while not self._closed.wait(_PERIOD):
            with self.lock:
                if self.playing:
                    self._schedule()

    def _schedule(self):
        now = self._tick_now()
        if self._stopping is not None:
            if now >= self._stopping:
                self.stop()
            return
        target = now + _LOOKAHEAD * SEQ_SCALE * self._bpm_speed
        if self._scheduled < 0:  # count-in
            end = min(0, target)
            self._clicks(self._scheduled, end, 0, True)
            self._scheduled = end
        while self._scheduled < target:
            segment = self._segments[-1]
            finish = segment.start + segment.length
            end = min(target, finish)
            if end > self._scheduled:
                self._notes(segment, self._scheduled, end)
                if self.metronome:
                    self._clicks(self._scheduled, end, segment.start, True)
                self._scheduled = end
            if end >= finish:
                following = self._next(segment)
                if following is None:
                    self._stopping = finish
                    return
                self._segments.append(following)

    def _next(self, segment):
        start, song = segment.start + segment.length, self.project["song"]
        if not self.song_mode or not song:
            return self._segment(start, self.pattern, None)
        if segment.entry is None:
            entry = (0, 0)
        else:
            index, repeat = segment.entry
            if index < len(song) and repeat + 1 < song[index][1]:
                entry = (index, repeat + 1)
            elif index + 1 < len(song):
                entry = (index + 1, 0)
            elif self.loop_song:
                entry = (0, 0)
            else:
                return None
        return self._segment(start, song[entry[0]][0], entry)

    def _notes(self, segment, begin, end):
        moment = time.monotonic()
        for tick, track, note, length in pattern_notes(self.project, segment.pattern):
            at = segment.start + tick
            if at < begin:
                continue
            if at >= end or tick >= segment.length:
                break
            if self._fresh.get(id(note)) == segment.start or not audible(self.project, track):
                continue  # just played by hand, or muted
            when = self._clock_at(at)
            self.sampler.schedule_on(when, track, note[1], note[2])
            self.sampler.schedule_off(max(when + 1, self._clock_at(at + length)), track, note[1])
            self.hits[track] = (moment + _LOOKAHEAD, note[2])

    def _clicks(self, begin, end, origin, accent):
        beat = -(-(begin - origin) // PPQ)  # the first beat at or after `begin`
        while origin + beat * PPQ < end:
            when = self._clock_at(origin + beat * PPQ)
            strong = accent and beat % 4 == 0
            key = 76 if strong else 77  # wood blocks
            self.sampler.schedule_on(when, CLICK_CHANNEL, key, 110 if strong else 80)
            self.sampler.schedule_off(when + SEQ_SCALE // 20, CLICK_CHANNEL, key)
            beat += 1

    # Performing

    def note_on(self, track, key, velocity):
        """Play a live note, and write it down while recording."""
        self.sampler.note_on(LIVE + track, key, velocity)
        self.hits[track] = (time.monotonic(), velocity)
        with self.lock:
            if self.recording:
                self._record(track, key, velocity)

    def note_off(self, track, key):
        self.sampler.note_off(LIVE + track, key)
        with self.lock:
            held = self._held.pop((track, key), None)
            if held:
                self._set_length(*held)

    def _record(self, track, key, velocity):
        segment, tick = self.position()
        if segment is None:
            if tick < -PPQ / 4:
                return  # practising during the count-in
            segment, tick = self._segments[0], 0
        if not self._take_started:
            self.on_take()
            self._take_started = True
        notes = self.project["patterns"][segment.pattern]["notes"][track]
        if not self.overdub and (segment.start, track) not in self._cleared:
            self._cleared.add((segment.start, track))
            notes.clear()
        place, born = quantized(tick, self.grid), segment.start
        if place >= segment.length:  # rounded up into the next pass
            place, born = 0, segment.start + segment.length
        place = int(place)
        if len(notes) >= MAX_NOTES:
            return
        notes[:] = [n for n in notes if n[0] != place or n[1] != key]
        note = [place, key, velocity, STEP]
        notes.append(note)
        self._fresh = {i: s for i, s in self._fresh.items() if s >= segment.start}
        self._fresh[id(note)] = born
        self._held[(track, key)] = (note, segment.start + tick, segment.length, track)
        self.revision += 1

    def _set_length(self, note, started, longest, track):
        if is_kit(self.project["tracks"][track]["instrument"]):
            return
        lasted = self._tick_now() - self.latency * SEQ_SCALE * self._bpm_speed - started
        grid = self.grid if self.grid > 1 else 1
        note[3] = int(max(grid // 2, STEP // 4, min(longest - 1, round(lasted))))
        self.revision += 1

    def _finish_held(self):
        for held in self._held.values():
            self._set_length(*held)
        self._held.clear()

    def level(self, track):
        """0.0-1.0: how recently and how hard a track played."""
        moment, velocity = self.hits[track]
        age = time.monotonic() - moment
        return velocity / 127 * max(0.0, 1 - age / 0.5) if age >= 0 else 0.0
