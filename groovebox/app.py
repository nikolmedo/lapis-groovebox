"""The application: one set of commands behind the screen, the controller and the web.

Every change goes through `do(command, **arguments)`, which runs the method
`op_<command>`. Arguments may come from the network, so each one checks its own.
"""

import json
import os
import secrets
import subprocess
import sys
import threading
import time
from collections import deque
from datetime import datetime
from pathlib import Path

from . import __version__, demo, i18n, model, paths, updates
from .audio import MAX_SAMPLE_SECONDS, NODE, SOURCES, Recorder, make_sample
from .catalog import Catalog, is_kit, lanes, sample_font
from .engine import Engine
from .fluid import LIVE, Sampler
from .model import BAR, PARAMS, PATTERNS, QUANTIZE, REPEATS, STEP, TRACKS, clamp
from .mpk import LEARNABLE, Controller
from .render import FORMATS

PAD_MODES = ("play", "steps", "tracks", "patterns")
_UNDO_LEVELS = 60
_MERGE = 1.2  # seconds in which changes of the same kind undo together
_NOTICE = 4.0


class Refused(ValueError):
    """The command cannot be done; the message is a translation key."""


class App:
    def __init__(self, audio=True, check_updates=False):
        paths.ensure()
        self.lock = threading.RLock()
        self.catalog = Catalog()
        self.sampler = Sampler()
        self.has_audio = audio and self.sampler.open_audio(NODE)
        self.sampler.open_sequencer()
        self.engine = Engine(self.sampler, self.lock)
        self.engine.on_take = lambda: self._checkpoint("take")
        self.recorder = Recorder()
        self.controller = Controller(self)
        self.selected_track = 0
        self.lane = {}  # track -> key the steps and pads refer to
        self.bar = 0
        self.pad_mode = "play"
        self.page = "mix"
        self.ui_events = deque(maxlen=64)
        self.wake_screen = lambda: None
        self.web_port = None
        self.jobs = []
        self.revision = 0
        self.changed = threading.Condition()
        self.visible = threading.Event()  # on display, or in use without one
        self.restart = threading.Event()  # the user accepted to open a new version
        self._notice = ("", {}, 0.0)
        self._taps, self._undo, self._redo = [], [], []
        self._merge = ("", 0.0)
        self._pads = {}
        self._flash = [0.0] * 16
        self._dirty = self._autosave_due = False
        self._load_config()
        self._set_project(self._last_project())
        self._closed = threading.Event()
        if audio:
            self.engine.start_thread()
        threading.Thread(target=self._housekeeping, name="autosave", daemon=True).start()
        self.updater = updates.Updater(self.visible, self.touch, check_updates)

    def close(self):
        self._closed.set()
        self.engine.close()
        if self.recorder.active:
            self.recorder.stop()
        self._autosave()
        self.sampler.close()

    # Settings and storage

    def _load_config(self):
        try:
            data = json.loads((paths.CONFIG / "config.json").read_text())
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        self.language = data.get("language")
        if self.language not in i18n.TABLES:
            self.language = i18n.system_language(os.environ)
        self.pin = str(data.get("pin") or f"{secrets.randbelow(10**6):06d}")
        saved = data.get("midi_map")
        self.midi_map = {k: v for k, v in saved.items()
                         if isinstance(v, dict) and v.get("action") in LEARNABLE} \
            if isinstance(saved, dict) else {}
        self.engine.metronome = data.get("metronome") is True
        self.engine.count_in = data.get("count_in") is not False
        self.engine.grid = clamp(data.get("grid"), 1, 48, STEP)
        self._save_config()

    def _save_config(self):
        path = paths.CONFIG / "config.json"
        paths.write_atomic(path, json.dumps({
            "language": self.language, "pin": self.pin, "midi_map": self.midi_map,
            "metronome": self.engine.metronome, "count_in": self.engine.count_in,
            "grid": self.engine.grid}, indent=1))
        path.chmod(0o600)

    def _last_project(self):
        try:
            return model.clean(json.loads((paths.CONFIG / "autosave.json").read_text()))
        except (OSError, ValueError):
            return demo.project()

    def _housekeeping(self):
        while not self._closed.wait(2):
            self._autosave()
            if self.recorder.active and self.recorder.source == "sample" \
                    and self.recorder.seconds > MAX_SAMPLE_SECONDS:
                self.press("sample_stop")

    def _autosave(self):
        with self.lock:
            if not self._autosave_due:
                return
            self._autosave_due = False
            text = json.dumps(self.project)
        paths.write_atomic(paths.CONFIG / "autosave.json", text)

    def _set_project(self, project):
        self.project = self.engine.project = project
        if self.engine.playing:
            self.engine.tempo_changed()
        self.sampler.apply_project(project)
        self._limit()

    def _limit(self):
        self.bar = min(self.bar, self.project["patterns"][self.engine.pattern]["bars"] - 1)

    # State

    def t(self, key, **values):
        return i18n.translate(self.language, key, **values)

    def touch(self, edited=False):
        """Announce a change; `edited` when it belongs in the saved song."""
        if edited:
            self._dirty = self._autosave_due = True
        with self.changed:
            self.revision += 1
            self.changed.notify_all()
        self.wake_screen()

    def notify(self, key, **values):
        self._notice = (key, values, time.monotonic())
        self.touch()

    @property
    def notice(self):
        key, values, moment = self._notice
        return self.t(key, **values) if key and time.monotonic() - moment < _NOTICE else ""

    @property
    def dirty(self):
        return self._dirty

    @property
    def busy(self):
        """Whether a restart now would interrupt something."""
        return self.engine.playing or self.recorder.active \
            or any(job["status"] == "working" for job in self.jobs)

    @property
    def update_text(self):
        return self.t(f"update_{self.updater.state}", version=self.updater.version)

    def instrument_name(self, track):
        return self.catalog.name(self.project["tracks"][track]["instrument"])

    def track_lanes(self, track):
        """[(key, label)] for a kit, or None for a melodic track."""
        instrument = self.project["tracks"][track]["instrument"]
        if not is_kit(instrument):
            return None
        return [(key, self.t(f"pad_{label}") if not label.isdigit() else label)
                for key, label in lanes(instrument)]

    def current_lane(self):
        kit = is_kit(self.project["tracks"][self.selected_track]["instrument"])
        return self.lane.get(self.selected_track, 36 if kit else 60)

    def pattern_notes(self):
        return self.project["patterns"][self.engine.pattern]["notes"][self.selected_track]

    def position(self):
        """What moves on its own, sent often."""
        with self.lock:
            segment, tick = self.engine.position()
            return {
                "playing": self.engine.playing, "recording": self.engine.recording,
                "count_in": self.engine.playing and segment is None,
                "tick": round(tick, 1), "pattern": segment.pattern if segment else None,
                "entry": segment.entry[0] if segment and segment.entry else None,
                "levels": [round(self.engine.level(t), 2) for t in range(TRACKS)],
                "tape": round(self.recorder.seconds, 1),
                "source": self.recorder.source if self.recorder.active else None,
                "notice": self.notice}

    def state(self):
        """Everything else, sent when it changes."""
        with self.lock:
            return {
                "version": __version__, "project": json.loads(json.dumps(self.project)),
                "names": [self.instrument_name(t) for t in range(TRACKS)],
                "lanes": [self.track_lanes(t) for t in range(TRACKS)],
                "track": self.selected_track, "pattern": self.engine.pattern,
                "lane": self.current_lane(), "bar": self.bar,
                "song_mode": self.engine.song_mode, "loop_song": self.engine.loop_song,
                "metronome": self.engine.metronome, "count_in": self.engine.count_in,
                "overdub": self.engine.overdub, "quantize": self.quantize,
                "pad_mode": self.pad_mode, "dirty": self._dirty,
                "undo": bool(self._undo), "redo": bool(self._redo),
                "language": self.language, "languages": i18n.languages(),
                "devices": self.controller.midi.devices if self.controller.midi else [],
                "learning": self.controller.learning, "midi_map": self.midi_map,
                "audio": self.has_audio, "jobs": self.jobs[-5:],
                "update": {"text": self.update_text, "state": self.updater.state}}

    @property
    def quantize(self):
        return next((name for name, grid in QUANTIZE.items() if grid == self.engine.grid), "off")

    # Commands

    def do(self, command, **arguments):
        method = getattr(self, f"op_{command}", None)
        if method is None:
            raise Refused("error_unknown")
        with self.lock:
            result = method(**arguments)
        self.touch()
        return result

    def press(self, command, **arguments):
        """Run a command from a button: problems become a message."""
        try:
            self.do(command, **arguments)
        except Refused as error:
            self.notify(str(error))
        except (OSError, RuntimeError) as error:
            print(command, repr(error), flush=True)
            self.notify("error_failed")

    def _checkpoint(self, kind=""):
        """Remember the song before a change. Quick changes of one kind count as one."""
        now = time.monotonic()
        last, moment = self._merge
        self._merge = (kind, now)
        if kind and kind != "take" and kind == last and now - moment < _MERGE:
            return
        self._undo.append(json.dumps(self.project))
        del self._undo[:-_UNDO_LEVELS]
        self._redo.clear()

    def _edited(self):
        self._dirty = self._autosave_due = True

    def _swap(self, source, target):
        if not source:
            raise Refused("nothing_to_undo")
        target.append(json.dumps(self.project))
        self.engine.stop_recording()
        self._set_project(json.loads(source.pop()))
        self._merge = ("", 0.0)
        self._edited()

    def op_undo(self):
        self._swap(self._undo, self._redo)

    def op_redo(self):
        self._swap(self._redo, self._undo)

    # Transport

    def op_toggle_play(self):
        self.engine.stop() if self.engine.playing else self.engine.play()

    def op_play(self):
        self.engine.play()

    def op_stop(self):
        self.engine.stop()
        self.sampler.silence()

    def op_restart(self):
        self.engine.stop()
        self.engine.play()

    def op_toggle_record(self):
        if self.engine.recording:
            self.engine.stop_recording()
        else:
            self.engine.play(record=True)
        self._edited()

    def op_toggle_overdub(self):
        self.engine.overdub = not self.engine.overdub
        self.notify("overdub_on" if self.engine.overdub else "overdub_off")

    def op_toggle_metronome(self):
        self.engine.metronome = not self.engine.metronome
        self._save_config()

    def op_toggle_count_in(self):
        self.engine.count_in = not self.engine.count_in
        self._save_config()

    def op_toggle_mode(self):
        if not self.engine.song_mode and not self.project["song"]:
            raise Refused("song_empty")
        self.engine.song_mode = not self.engine.song_mode
        self.notify("mode_song" if self.engine.song_mode else "mode_pattern")

    def op_toggle_loop_song(self):
        self.engine.loop_song = not self.engine.loop_song

    def op_bpm(self, value):
        self._checkpoint("bpm")
        self.project["bpm"] = round(clamp(value, 40.0, 240.0, self.project["bpm"]), 1)
        self.engine.tempo_changed()
        self._edited()

    def op_tap(self):
        now = time.monotonic()
        self._taps = [t for t in self._taps if now - t < 6][-5:]
        if self._taps and now - self._taps[-1] > 2:
            self._taps.clear()
        self._taps.append(now)
        if len(self._taps) > 2:
            self.op_bpm(60 * (len(self._taps) - 1) / (now - self._taps[0]))

    def op_swing(self, value):
        self._checkpoint("swing")
        self.project["swing"] = clamp(value, 50, 75, 50)
        self._edited()

    def op_master(self, value):
        self._checkpoint("master")
        self.project["master"] = clamp(value, 0, 100, 80)
        self.sampler.apply_master(self.project)
        self._edited()

    def op_quantize(self, name):
        if name not in QUANTIZE:
            raise Refused("error_unknown")
        self.engine.grid = QUANTIZE[name]
        self._save_config()

    def op_next_quantize(self, step=1):
        names = list(QUANTIZE)
        name = names[(names.index(self.quantize) + step) % len(names)]
        self.op_quantize(name)
        self.notify("quantize_is", value=self.t("off") if name == "off" else name)

    # Tracks

    def _track(self, track):
        return clamp(self.selected_track if track is None else track, 0, TRACKS - 1)

    def op_select_track(self, track):
        self.selected_track = self._track(track)

    def op_next_track(self):
        self.selected_track = (self.selected_track + 1) % TRACKS

    def op_previous_track(self):
        self.selected_track = (self.selected_track - 1) % TRACKS

    def op_mute(self, track=None):
        self._flag(self._track(track), "mute")

    def op_solo(self, track=None):
        self._flag(self._track(track), "solo")

    def _flag(self, track, name):
        self._checkpoint()
        self.project["tracks"][track][name] = not self.project["tracks"][track][name]
        for index in range(TRACKS):
            if not model.audible(self.project, index):
                self.sampler.release(index)
        self._edited()

    def op_param(self, param, value, track=None):
        if param not in PARAMS:
            raise Refused("error_unknown")
        track = self._track(track)
        self._checkpoint(f"{param}{track}")
        settings = self.project["tracks"][track]
        settings[param] = clamp(value, 0, 127, settings[param])
        self.sampler.apply_track(track, settings)
        self._edited()

    def op_instrument(self, instrument, track=None):
        track = self._track(track)
        if not model.valid_instrument(instrument) or instrument not in self.catalog.names:
            raise Refused("error_unknown")
        self._checkpoint(f"instrument{track}")
        self.sampler.release(track)
        self.sampler.release(LIVE + track)
        self.project["tracks"][track]["instrument"] = instrument
        self.lane.pop(track, None)
        self.sampler.apply_track(track, self.project["tracks"][track])
        self._edited()

    # Patterns

    def op_pattern(self, pattern):
        self.engine.pattern = clamp(pattern, 0, PATTERNS - 1)
        self._limit()

    def op_next_pattern(self):
        self.op_pattern((self.engine.pattern + 1) % PATTERNS)

    def op_previous_pattern(self):
        self.op_pattern((self.engine.pattern - 1) % PATTERNS)

    def op_bars(self, bars):
        self._checkpoint("bars")
        self.project["patterns"][self.engine.pattern]["bars"] = clamp(bars, 1, model.MAX_BARS)
        self._limit()
        self._edited()

    def op_copy_pattern(self, target):
        """Copy the current pattern over another one and go to it."""
        target = clamp(target, 0, PATTERNS - 1)
        self._checkpoint()
        self.project["patterns"][target] = json.loads(
            json.dumps(self.project["patterns"][self.engine.pattern]))
        self.op_pattern(target)
        self._edited()

    def op_double_pattern(self):
        """Twice as long, with the second half equal to the first."""
        pattern = self.project["patterns"][self.engine.pattern]
        if pattern["bars"] * 2 > model.MAX_BARS:
            raise Refused("pattern_too_long")
        self._checkpoint()
        length = pattern["bars"] * BAR
        for notes in pattern["notes"]:
            notes[:] = [n for n in notes if n[0] < length]
            notes += [[n[0] + length, *n[1:]] for n in notes]
        pattern["bars"] *= 2
        self._edited()

    def op_clear_track(self, track=None):
        self._checkpoint()
        self.project["patterns"][self.engine.pattern]["notes"][self._track(track)].clear()
        self._edited()

    def op_clear_pattern(self):
        self._checkpoint()
        self.project["patterns"][self.engine.pattern] = model.new_pattern(
            self.project["patterns"][self.engine.pattern]["bars"])
        self._edited()

    def op_lane(self, key):
        self.lane[self.selected_track] = clamp(key, 0, 127, 60)

    def op_bar(self, bar):
        self.bar = clamp(bar, 0, model.MAX_BARS - 1)
        self._limit()

    def op_note(self, tick, key, velocity=100, length=STEP, track=None):
        """Add a note, replacing one that starts at the same time on the same key."""
        notes = self.project["patterns"][self.engine.pattern]["notes"][self._track(track)]
        note = model.clean_note([tick, key, velocity, length])
        if len(notes) >= model.MAX_NOTES:
            raise Refused("error_failed")
        self._checkpoint("note")
        notes[:] = [n for n in notes if n[:2] != note[:2]] + [note]
        self._edited()

    def op_remove_note(self, tick, key, track=None):
        notes = self.project["patterns"][self.engine.pattern]["notes"][self._track(track)]
        self._checkpoint("note")
        notes[:] = [n for n in notes if n[:2] != [tick, key]]
        self._edited()

    def step_notes(self, step, key):
        """Notes of the selected track that belong to a step, played early or late."""
        start = step * STEP
        return [n for n in self.pattern_notes()
                if n[1] == key and start - STEP / 2 <= n[0] < start + STEP / 2]

    def op_toggle_step(self, step, key=None, velocity=100):
        step = clamp(step, 0, model.MAX_BARS * 16 - 1)
        key = self.current_lane() if key is None else clamp(key, 0, 127, 60)
        present = self.step_notes(step, key)
        if present:
            self._checkpoint()
            notes = self.pattern_notes()
            notes[:] = [n for n in notes if n not in present]
            self._edited()
        else:
            self.op_note(step * STEP, key, velocity)

    # Song

    def op_song(self, entries):
        if not isinstance(entries, list) or len(entries) > model.MAX_SONG:
            raise Refused("error_unknown")
        self._checkpoint("song")
        self.project["song"] = model.clean({"song": entries})["song"]
        if not self.project["song"]:
            self.engine.song_mode = False
        self._edited()

    def op_song_append(self, pattern=None):
        pattern = self.engine.pattern if pattern is None else pattern
        self.op_song(self.project["song"] + [[pattern, 1]])

    def op_song_cycle(self, index):
        """Next number of repeats for an entry; after the last one, remove it."""
        song = [list(entry) for entry in self.project["song"]]
        if not 0 <= clamp(index, -1, 9999, -1) < len(song):
            raise Refused("error_unknown")
        larger = [r for r in REPEATS if r > song[index][1]]
        if larger:
            song[index][1] = larger[0]
        else:
            del song[index]
        self.op_song(song)

    # Files

    def _default_name(self):
        return datetime.now().strftime("Groove %Y-%m-%d %H.%M")

    def op_new(self, name=None):
        self._checkpoint()
        self.engine.stop()
        fresh = model.new_project(paths.safe_name(name) if name else self._default_name())
        self.engine.song_mode = False
        self.engine.pattern = self.bar = 0
        self._set_project(fresh)
        self._edited()

    def op_demo(self):
        self._checkpoint()
        self.engine.stop()
        self._set_project(demo.project())
        self._edited()

    def op_save(self, name=None):
        name = paths.safe_name(name or self.project["name"], self._default_name())
        self.project["name"] = name
        paths.write_atomic(paths.DATA / "projects" / f"{name}.json",
                           json.dumps(self.project, ensure_ascii=False))
        self._dirty, self._autosave_due = False, True
        self.notify("saved_as", name=name)

    def op_save_copy(self):
        base = paths.safe_name(self.project["name"])
        self.op_save(paths.unique("projects", base, ".json").stem)

    def op_load(self, name):
        path = paths.resolve("projects", name)
        if not path:
            raise Refused("error_missing")
        try:
            project = model.clean(json.loads(path.read_text(encoding="utf-8")))
        except (ValueError, RecursionError) as error:
            raise Refused("error_not_project") from error
        project["name"] = path.stem
        self._checkpoint()
        self.engine.stop()
        self.engine.song_mode, self.engine.pattern, self.bar = bool(project["song"]), 0, 0
        self._set_project(project)
        self._dirty, self._autosave_due = False, True
        self.notify("opened", name=path.stem)

    def op_delete(self, kind, name):
        path = paths.resolve(kind, name)
        if not path:
            raise Refused("error_missing")
        path.unlink()
        if kind == "samples":
            self._drop_sample(name)

    def _drop_sample(self, name):
        font = sample_font(name)
        self.sampler.forget_sample(font)
        font.unlink(missing_ok=True)
        self.catalog.refresh_samples()
        self.sampler.apply_project(self.project)

    def op_rename(self, kind, name, new):
        path = paths.resolve(kind, name)
        if not path:
            raise Refused("error_missing")
        target = path.with_name(paths.safe_name(new) + path.suffix)
        if target == path:
            return
        if target.exists():
            raise Refused("error_exists")
        if kind == "samples":  # songs refer to samples by name
            if any(name in t["instrument"] for t in self.project["tracks"]):
                raise Refused("error_in_use")
            sample_font(name).replace(sample_font(target.name))
        path.rename(target)
        if kind == "projects" and path.stem == self.project["name"]:
            self.project["name"] = target.stem
            self._autosave_due = True
        self.catalog.refresh_samples()

    def add_project(self, name, data):
        """Store an uploaded project."""
        try:
            project = model.clean(json.loads(data))
        except (ValueError, RecursionError) as error:
            raise Refused("error_not_project") from error
        path = paths.unique("projects", paths.safe_name(Path(name).stem), ".json")
        project["name"] = path.stem
        paths.write_atomic(path, json.dumps(project, ensure_ascii=False))
        self.touch()
        return path.name

    def add_sample(self, name, source, assign=False):
        """Turn an audio file into an instrument."""
        with self.lock:
            path = paths.unique("samples", paths.safe_name(Path(name).stem, "sample"), ".wav")
        try:
            make_sample(source, path, sample_font(path.name))
        except (ValueError, OSError, subprocess.SubprocessError) as error:
            print("sample:", repr(error), flush=True)
            sample_font(path.name).unlink(missing_ok=True)
            raise Refused("sample_empty") from error
        with self.lock:
            self.catalog.refresh_samples()
            if assign:
                self.op_instrument(f"sample:{path.name}")
        self.notify("sample_ready", name=path.stem)
        return path.name

    # Export

    def op_export(self, kind, whole=None):
        if kind not in FORMATS:
            raise Refused("error_unknown")
        if any(job["status"] == "working" for job in self.jobs):
            raise Refused("export_busy")
        song = bool(self.project["song"]) if whole is None else whole is True
        order = model.song_order(self.project, None if song else self.engine.pattern)
        if not any(self.project["patterns"][p]["notes"][t] for p in order for t in range(TRACKS)):
            raise Refused("export_empty")
        stem = paths.safe_name(self.project["name"])
        if not song:
            stem += f" - P{self.engine.pattern + 1}"
        if kind == "stems":
            stem += " stems"
        path = paths.unique("exports", stem, ".zip" if kind == "stems" else f".{kind}")
        job = {"name": path.name, "status": "working"}
        self.jobs.append(job)
        request = json.dumps({"project": self.project, "order": order, "kind": kind,
                              "out": str(path)})
        threading.Thread(target=self._export, args=(job, request), daemon=True).start()
        self.notify("export_started", name=path.name)

    def _export(self, job, request):
        try:
            result = subprocess.run([sys.executable, "-m", "groovebox.render"], input=request,
                                    text=True, capture_output=True, timeout=1800,
                                    cwd=Path(__file__).parent.parent)
            failure = result.stderr if result.returncode else ""
        except (OSError, subprocess.SubprocessError) as error:
            failure = repr(error)
        job["status"] = "failed" if failure else "done"
        if failure:
            print("export:", failure, flush=True)
        self.notify("export_failed" if failure else "export_done", name=job["name"])

    # Recording audio

    def op_tape_start(self, source="mix"):
        if source not in SOURCES:
            raise Refused("error_unknown")
        self._need_audio()
        name = datetime.now().strftime("Take %Y-%m-%d %H.%M.%S")
        self._start_recorder(paths.unique("recordings", name, ".wav"), source)
        self.notify("tape_started")

    def _need_audio(self):
        if not self.has_audio:
            raise Refused("no_audio")
        if self.recorder.active:
            raise Refused("tape_busy")

    def _start_recorder(self, path, source):
        try:
            self.recorder.start(path, source)
        except (RuntimeError, OSError, subprocess.SubprocessError) as error:
            print("recorder:", repr(error), flush=True)
            raise Refused("tape_failed") from error

    def op_tape_stop(self):
        if not self.recorder.active or self.recorder.source == "sample":
            raise Refused("nothing_recording")
        path = self.recorder.stop()
        self.notify("tape_saved", name=path.name)

    def op_sample_start(self):
        self._need_audio()
        self._start_recorder(paths.DATA / "samples" / ".incoming.wav", "mic")
        self.recorder.source = "sample"
        self.notify("sample_speak")

    def op_sample_stop(self):
        if not self.recorder.active or self.recorder.source != "sample":
            raise Refused("nothing_recording")
        path = self.recorder.stop()
        threading.Thread(target=self._finish_sample, args=(path,), daemon=True).start()

    def _finish_sample(self, path):
        try:
            self.add_sample(datetime.now().strftime("Mic %m-%d %H.%M.%S"), path, assign=True)
        except Refused as error:
            self.notify(str(error))
        finally:
            path.unlink(missing_ok=True)

    # Settings

    def op_language(self, code):
        if code not in i18n.TABLES:
            raise Refused("error_unknown")
        self.language = code
        self._save_config()

    def op_pad_mode(self, mode):
        if mode not in PAD_MODES:
            raise Refused("error_unknown")
        self.pad_mode = mode

    def op_next_pad_mode(self, step=1):
        self.pad_mode = PAD_MODES[(PAD_MODES.index(self.pad_mode) + step) % len(PAD_MODES)]
        self.notify("pads_are", mode=self.t(f"pad_mode_{self.pad_mode}"))

    def op_learn(self, action):
        if action is not None and action not in LEARNABLE:
            raise Refused("error_unknown")
        self.controller.learn(action)

    def op_forget(self, signature):
        self.midi_map.pop(signature, None)
        self._save_config()

    def learned(self, signature, action, relative):
        with self.lock:
            self.midi_map = {**self.midi_map,
                             signature: {"action": action, "relative": relative}}
            self._save_config()
        self.notify("learned", action=self.t(f"action_{action}"))

    def op_update(self):
        """Look for a new version or, when there is one, restart into it."""
        if self.updater.state != updates.READY:
            self.updater.check()
        elif self.busy:
            raise Refused("update_busy")
        else:
            self.updater.prompt = False
            self.restart.set()
            self.wake_screen()

    def op_new_pin(self):
        self.pin = f"{secrets.randbelow(10**6):06d}"
        self._save_config()

    def op_preview(self, key, velocity=100, track=None):
        """Sound a note briefly, for the web panel."""
        track, key = self._track(track), clamp(key, 0, 127, 60)
        self.sampler.note_on(LIVE + track, key, clamp(velocity, 1, 127, 100))
        timer = threading.Timer(0.35, self.sampler.note_off, (LIVE + track, key))
        timer.daemon = True
        timer.start()

    # Controller

    def live_note(self, track, key, velocity):
        if velocity:
            self.engine.note_on(track, key, velocity)
        else:
            self.engine.note_off(track, key)
        if self.engine.recording:
            self.touch(edited=True)

    def wheel(self, name, value):
        channel = LIVE + self.selected_track
        if name == "bend":
            self.sampler.bend(channel, value)
        elif name == "sustain":
            for track in range(TRACKS):  # lifting it must reach a track selected before
                if track == self.selected_track or value < 64:
                    self.sampler.cc(LIVE + track, 64, value)
        else:
            self.sampler.cc(channel, 1, value)

    def drum_track(self):
        """The track the pads play: the selected one if it is a kit, or the first kit."""
        kits = [t for t in range(TRACKS) if is_kit(self.project["tracks"][t]["instrument"])]
        if self.selected_track in kits or not kits:
            return self.selected_track
        return kits[0]

    def pad(self, pad, velocity):
        if not velocity:
            held = self._pads.pop(pad, None)
            if held:
                self.live_note(*held, 0)
            return
        self._flash[pad] = time.monotonic()
        if self.pad_mode == "play":
            track = self.drum_track()
            instrument = self.project["tracks"][track]["instrument"]
            key = lanes(instrument)[pad][0] if is_kit(instrument) else 60 + pad
            self._pads[pad] = (track, key)
            if track == self.selected_track:
                self.lane[track] = key
            self.live_note(track, key, velocity)
        elif self.pad_mode == "steps":
            self.press("toggle_step", step=self.bar * 16 + pad, velocity=velocity)
        elif self.pad_mode == "tracks":
            if pad < TRACKS:
                self.press("select_track", track=pad)
            else:
                self.press("mute", track=pad - TRACKS)
        else:
            self.press("pattern", pattern=pad)

    def lights(self):
        """What the controller's lights should show."""
        with self.lock:
            segment, tick = self.engine.position()
            pads = ["off"] * 16
            if self.pad_mode == "play":
                now = time.monotonic()
                pads = ["hit" if now - t < 0.12 else "drum" for t in self._flash]
            elif self.pad_mode == "steps":
                key = self.current_lane()
                for n in range(16):
                    pads[n] = "on" if self.step_notes(self.bar * 16 + n, key) else "off"
                if segment and segment.pattern == self.engine.pattern \
                        and tick // BAR == self.bar:
                    pads[int(tick % BAR // STEP)] = "now"
            elif self.pad_mode == "tracks":
                for n in range(TRACKS):
                    pads[n] = "now" if n == self.selected_track else "dim"
                    pads[n + 8] = "on" if model.audible(self.project, n) else "muted"
            else:
                for n, pattern in enumerate(self.project["patterns"]):
                    pads[n] = "dim" if any(pattern["notes"]) else "off"
                pads[self.engine.pattern] = "queued" if segment else "on"
                if segment:
                    pads[segment.pattern] = "now"
            return {"play": self.engine.playing, "record": self.engine.recording,
                    "overdub": self.engine.overdub, "loop": self.engine.song_mode, "pads": pads}

    def controller_text(self):
        """Three lines and eight (name, value) pairs for the controller's display."""
        with self.lock:
            track = self.project["tracks"][self.selected_track]
            lines = [f"{self.selected_track + 1} {self.instrument_name(self.selected_track)}",
                     self.notice or f"P{self.engine.pattern + 1}  {self.project['bpm']:g} BPM",
                     f"{self.t('pads')}: {self.t('pad_mode_' + self.pad_mode)}"]
            if self.page == "mix":
                return lines, [(f"{self.t('track')} {n + 1}"[:8], str(t["volume"]))
                               for n, t in enumerate(self.project["tracks"])]
            return lines, [(self.t(f"param_{p}"), str(track[p])) for p in PARAMS]

    def knob(self, index, value, absolute=False):
        """On the mixer the knobs are the eight volumes; elsewhere, the track's sound."""
        track = index if self.page == "mix" else self.selected_track
        param = "volume" if self.page == "mix" else PARAMS[index]
        with self.lock:
            current = self.project["tracks"][track][param]
            self.press("param", param=param, track=track,
                       value=value if absolute else current + value)

    def encoder(self, steps, shift):
        self.ui_events.append(("page" if shift else "turn", steps))
        self.wake_screen()

    def op_push(self):
        self.ui_events.append(("push", 1))

    def web_address(self):
        """The panel's address on the local network."""
        import socket

        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
                probe.connect(("192.0.2.1", 9))  # sends nothing: it only picks the interface
                return f"{probe.getsockname()[0]}:{self.web_port}"
        except OSError:
            return f"localhost:{self.web_port}"
