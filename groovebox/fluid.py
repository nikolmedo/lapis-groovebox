"""The sampler: a thin layer over the system's libfluidsynth, through ctypes.

Channels: 0-7 play the sequenced notes of the eight tracks and 16-23 play what
the performer plays live on them, so a live note never cuts a sequenced one.
"""

import ctypes as C
import os

from .catalog import FONT_FILES, resolve_instrument
from .model import TRACKS, audible

RATE = 48000
LIVE = 16
CLICK_CHANNEL = 15
SEQ_SCALE = 2000  # sequencer ticks per second; a 32-bit counter lasts 24 days

_P, _I, _F, _D, _S = C.c_void_p, C.c_int, C.c_float, C.c_double, C.c_char_p
_lib = C.CDLL("libfluidsynth.so.3")


def _declare(name, result, *arguments):
    function = getattr(_lib, name)
    function.restype, function.argtypes = result, arguments
    return function


_LOG = C.CFUNCTYPE(None, _I, _S, _P)
_quiet = _LOG(lambda level, message, data: None)
_declare("fluid_set_log_function", _P, _I, _LOG, _P)
for _level in (3, 4):  # information and debug
    _lib.fluid_set_log_function(_level, _quiet, None)

_declare("new_fluid_settings", _P)
_declare("delete_fluid_settings", None, _P)
_declare("fluid_settings_setint", _I, _P, _S, _I)
_declare("fluid_settings_setnum", _I, _P, _S, _D)
_declare("fluid_settings_setstr", _I, _P, _S, _S)
_declare("new_fluid_synth", _P, _P)
_declare("delete_fluid_synth", None, _P)
_declare("fluid_synth_sfload", _I, _P, _S, _I)
_declare("fluid_synth_sfunload", _I, _P, _I, _I)
_declare("fluid_synth_get_sfont_by_id", _P, _P, _I)
_declare("fluid_sfont_iteration_start", None, _P)
_declare("fluid_sfont_iteration_next", _P, _P)
_declare("fluid_preset_get_name", _S, _P)
_declare("fluid_preset_get_banknum", _I, _P)
_declare("fluid_preset_get_num", _I, _P)
_declare("fluid_synth_program_select", _I, _P, _I, _I, _I, _I)
_declare("fluid_synth_noteon", _I, _P, _I, _I, _I)
_declare("fluid_synth_noteoff", _I, _P, _I, _I)
_declare("fluid_synth_cc", _I, _P, _I, _I, _I)
_declare("fluid_synth_pitch_bend", _I, _P, _I, _I)
_declare("fluid_synth_all_notes_off", _I, _P, _I)
_declare("fluid_synth_all_sounds_off", _I, _P, _I)
_declare("fluid_synth_set_gen", _I, _P, _I, _I, _F)
_declare("fluid_synth_set_gain", None, _P, _F)
_declare("fluid_synth_get_active_voice_count", _I, _P)
_declare("fluid_synth_write_float", _I, _P, _I, _P, _I, _I, _P, _I, _I)
_declare("new_fluid_audio_driver", _P, _P, _P)
_declare("delete_fluid_audio_driver", None, _P)
_declare("new_fluid_sequencer2", _P, _I)
_declare("delete_fluid_sequencer", None, _P)
_declare("fluid_sequencer_set_time_scale", None, _P, _D)
_declare("fluid_sequencer_register_fluidsynth", C.c_short, _P, _P)
_declare("fluid_sequencer_get_tick", C.c_uint, _P)
_declare("fluid_sequencer_remove_events", None, _P, C.c_short, C.c_short, _I)
_declare("fluid_sequencer_send_at", _I, _P, _P, C.c_uint, _I)
_declare("new_fluid_event", _P)
_declare("delete_fluid_event", None, _P)
_declare("fluid_event_set_source", None, _P, C.c_short)
_declare("fluid_event_set_dest", None, _P, C.c_short)
_declare("fluid_event_noteon", None, _P, _I, C.c_short, C.c_short)
_declare("fluid_event_noteoff", None, _P, _I, C.c_short)

_FILTER_CUTOFF, _FILTER_Q, _CHORUS, _REVERB, _ATTACK, _RELEASE = 8, 9, 15, 16, 34, 38


def _bipolar(value, below, above):
    """Map 0-127 with 64 in the middle to `below`..0..`above`."""
    return (64 - value) / 64 * below if value < 64 else (value - 64) / 63 * above


def presets_in(path):
    """[(bank, program, name)] of a SoundFont."""
    synth = Sampler(fonts=())
    try:
        handle = _lib.fluid_synth_sfload(synth.synth, os.fsencode(path), 0)
        font = _lib.fluid_synth_get_sfont_by_id(synth.synth, handle)
        if handle < 0 or not font:
            return []
        found = []
        _lib.fluid_sfont_iteration_start(font)
        while preset := _lib.fluid_sfont_iteration_next(font):
            found.append((_lib.fluid_preset_get_banknum(preset), _lib.fluid_preset_get_num(preset),
                          _lib.fluid_preset_get_name(preset).decode("latin-1").strip()))
        return sorted(found)
    finally:
        synth.close()


class Sampler:
    """A FluidSynth instance: offline by default, heard after `open_audio()`."""

    def __init__(self, fonts=None, cores=1):
        s = self._settings = _lib.new_fluid_settings()
        for name, value in {b"synth.midi-channels": 32, b"synth.polyphony": 200,
                            b"synth.cpu-cores": cores, b"audio.period-size": 256,
                            b"audio.periods": 2, b"audio.realtime-prio": 70}.items():
            _lib.fluid_settings_setint(s, name, value)
        _lib.fluid_settings_setnum(s, b"synth.sample-rate", RATE)
        _lib.fluid_settings_setnum(s, b"synth.gain", 0.8)
        self.synth = _lib.new_fluid_synth(s)
        self._driver = self.sequencer = None
        self._fonts, self._samples, self._selected = {}, {}, {}
        for key, path in (FONT_FILES() if fonts is None else dict(fonts)).items():
            handle = _lib.fluid_synth_sfload(self.synth, os.fsencode(path), 0)
            if handle >= 0:
                self._fonts[key] = handle

    def close(self):
        if self._driver:
            _lib.delete_fluid_audio_driver(self._driver)
        if self.sequencer:
            _lib.delete_fluid_event(self._event)
            _lib.delete_fluid_sequencer(self.sequencer)
        _lib.delete_fluid_synth(self.synth)
        _lib.delete_fluid_settings(self._settings)
        self._driver = self.sequencer = self.synth = None

    # Output

    def open_audio(self, node_name):
        """Play through PipeWire. False when there is no audio server."""
        try:
            C.CDLL("libpipewire-0.3.so.0").pw_init(None, None)
        except OSError:
            return False
        _lib.fluid_settings_setstr(self._settings, b"audio.driver", b"pipewire")
        os.environ["PIPEWIRE_PROPS"] = f'{{ node.name = "{node_name}" }}'
        try:
            self._driver = _lib.new_fluid_audio_driver(self._settings, self.synth)
        finally:
            del os.environ["PIPEWIRE_PROPS"]  # or every child process would inherit the name
        return bool(self._driver)

    def open_sequencer(self):
        """A clock that advances with the rendered audio, for sample-accurate notes."""
        self.sequencer = _lib.new_fluid_sequencer2(0)
        _lib.fluid_sequencer_set_time_scale(self.sequencer, SEQ_SCALE)
        self._dest = _lib.fluid_sequencer_register_fluidsynth(self.sequencer, self.synth)
        self._event = _lib.new_fluid_event()
        _lib.fluid_event_set_source(self._event, -1)
        _lib.fluid_event_set_dest(self._event, self._dest)

    def render(self, frames, buffer):
        """Write `frames` stereo float frames into a c_float array."""
        _lib.fluid_synth_write_float(self.synth, frames, buffer, 0, 2, buffer, 1, 2)

    # Sequencer. The caller serializes these: they share one event object.

    def now(self):
        return _lib.fluid_sequencer_get_tick(self.sequencer)

    def schedule_on(self, when, channel, key, velocity):
        _lib.fluid_event_noteon(self._event, channel, key, velocity)
        _lib.fluid_sequencer_send_at(self.sequencer, self._event, when, 1)

    def schedule_off(self, when, channel, key):
        _lib.fluid_event_noteoff(self._event, channel, key)
        _lib.fluid_sequencer_send_at(self.sequencer, self._event, when, 1)

    def unschedule(self):
        _lib.fluid_sequencer_remove_events(self.sequencer, -1, self._dest, -1)

    # Playing

    def note_on(self, channel, key, velocity):
        _lib.fluid_synth_noteon(self.synth, channel, key, velocity)

    def note_off(self, channel, key):
        _lib.fluid_synth_noteoff(self.synth, channel, key)

    def cc(self, channel, number, value):
        _lib.fluid_synth_cc(self.synth, channel, number, value)

    def bend(self, channel, value):
        _lib.fluid_synth_pitch_bend(self.synth, channel, value)

    def release(self, channel):
        _lib.fluid_synth_all_notes_off(self.synth, channel)

    def silence(self):
        _lib.fluid_synth_all_sounds_off(self.synth, -1)

    @property
    def voices(self):
        return _lib.fluid_synth_get_active_voice_count(self.synth)

    # Project settings

    def _select(self, channel, instrument_id):
        if self._selected.get(channel) == instrument_id:
            return
        found = resolve_instrument(instrument_id, self._fonts)
        if not found:
            return
        font, bank, program = found
        if isinstance(font, str):
            handle = self._fonts[font]
        else:  # the SoundFont built from a user's sample
            if font not in self._samples:
                self._samples[font] = _lib.fluid_synth_sfload(self.synth, os.fsencode(font), 0)
            handle = self._samples[font]
        if handle >= 0:
            _lib.fluid_synth_program_select(self.synth, channel, handle, bank, program)
            self._selected[channel] = instrument_id

    def forget_sample(self, path):
        """Unload a sample's SoundFont, because it was replaced or deleted."""
        handle = self._samples.pop(path, None)
        if handle is not None and handle >= 0:
            _lib.fluid_synth_sfunload(self.synth, handle, 0)
            self._selected = {c: i for c, i in self._selected.items()
                              if not i.startswith("sample:")}

    def apply_track(self, index, track, live=True):
        """Send a track's instrument and tone to its channels."""
        for channel in (index, LIVE + index) if live else (index,):
            self._select(channel, track["instrument"])
            self.cc(channel, 7, track["volume"])
            self.cc(channel, 10, track["pan"])
            for generator, amount in (
                    (_FILTER_CUTOFF, _bipolar(track["cutoff"], -7000, 3500)),
                    (_FILTER_Q, track["resonance"] / 127 * 240),
                    (_ATTACK, track["attack"] / 127 * 11000),
                    (_RELEASE, _bipolar(track["release"], -5000, 4000)),
                    (_REVERB, track["reverb"] / 127 * 700),
                    (_CHORUS, track["chorus"] / 127 * 700)):
                _lib.fluid_synth_set_gen(self.synth, channel, generator, amount)

    def apply_project(self, project, live=True):
        for index in range(TRACKS):
            self.apply_track(index, project["tracks"][index], live)
        self.apply_master(project)
        self._select(CLICK_CHANNEL, "gu:128:0")
        self.cc(CLICK_CHANNEL, 7, 90)

    def apply_master(self, project):
        # At the default volume a full mix peaks near -6 dBFS: there is no limiter.
        _lib.fluid_synth_set_gain(self.synth, project["master"] / 100 * 0.6)


__all__ = ["Sampler", "presets_in", "audible", "RATE", "LIVE", "CLICK_CHANNEL", "SEQ_SCALE"]
