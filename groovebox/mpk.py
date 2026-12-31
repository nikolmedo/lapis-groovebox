"""The Akai MPK mini IV as a control surface; any other keyboard just plays notes.

In its DAW preset the controller keeps notes on its MIDI port and sends every
button as a CC on its DAW port. That port also takes SysEx for its color display
and note messages for the pad lights. See docs/mpk-mini-iv.md.
"""

import threading
import time

from .i18n import plain

_PAD_CHANNEL, _FIRST_PAD = 9, 36
_CONTROL_ROLES = ("daw", "plugin", "software")

# Button CCs on the control ports.
_BUTTONS = {13: "push", 73: "undo", 74: "loop", 76: "play", 77: "record", 78: "overdub",
            80: "minus", 81: "plus", 82: "tap"}
_SHIFT, _ENCODER, _KNOBS = 17, 14, range(24, 32)

# Button -> command, alone and with SHIFT.
_ACTIONS = {
    "undo": ("undo", "redo"), "loop": ("toggle_mode", "toggle_mode"),
    "play": ("toggle_play", "restart"), "record": ("toggle_record", "next_quantize"),
    "overdub": ("toggle_overdub", "toggle_overdub"),
    "minus": ("previous_track", "previous_pattern"), "plus": ("next_track", "next_pattern"),
    "tap": ("tap", "toggle_metronome"), "push": ("push", "next_pad_mode"),
}
LEARNABLE = (*(f"knob{n}" for n in range(1, 9)), "toggle_play", "toggle_record", "stop", "undo",
             "redo", "tap", "toggle_metronome", "toggle_overdub", "toggle_mode",
             "previous_track", "next_track", "previous_pattern", "next_pattern", "next_pad_mode")

_FULL, _HALF, _PULSE = 6, 0, 10  # a light's brightness is the message's channel
_WHITE, _GREY, _RED, _AMBER, _GREEN, _BLUE = 3, 1, 5, 9, 21, 45
_DISPLAY, _DISPLAY_COLOR, _QUERY, _PARAMETERS, _REPLY = 16, 17, 25, 29, 28
_MODE, _PADS_TO_NOTES = 45, 46
_SAME_EVENT = 0.006  # seconds in which another port may repeat a message


def sysex(command, *payload):
    size = len(payload)
    return bytes((0xF0, 0x47, 0, 0x5D, command, size >> 7, size & 127, *payload, 0xF7))


def signed(value):
    """Two's complement in seven bits: 1 is one step right and 127 one step left."""
    return value - 128 if value > 63 else value


class Controller:
    def __init__(self, app):
        self.app, self.midi = app, None
        self._shift = False
        self._recent = {}
        self._sounding = {}
        self._learning, self._heard = None, []
        self._shown = {}
        self._refresh = threading.Event()

    def attach(self, midi):
        self.midi = midi
        threading.Thread(target=self._feedback, name="mpk", daemon=True).start()

    @property
    def is_mpk(self):
        return bool(self.midi) and any("MPK mini IV" in name for name in self.midi.devices)

    def devices_changed(self, names):
        self._shown.clear()
        self._refresh.set()
        self.app.touch()

    # Input

    def handle(self, role, message):
        if message[0] == 0xF0:
            self._sysex(role, message)
            return
        now, key = time.monotonic(), message[:2]
        value, port, moment = self._recent.get(key, (None, role, 0))
        if value == message[2:] and port != role and now - moment < _SAME_EVENT:
            return
        self._recent[key] = (message[2:], role, now)

        kind, channel = message[0] & 0xF0, message[0] & 15
        if self._learn(message) or self._custom(message):
            return
        if kind in (0x90, 0x80):
            down = kind == 0x90 and message[2] > 0
            if role in _CONTROL_ROLES and channel != _PAD_CHANNEL and message[1] in _BUTTONS:
                self._button(message[1], down)  # user presets can send buttons as notes
            else:
                self._note(channel, message[1], message[2] if down else 0)
        elif kind == 0xB0:
            self._cc(role, message[1], message[2])
        elif kind == 0xE0:
            self.app.wheel("bend", message[1] | message[2] << 7)

    def _sysex(self, role, message):
        if message[1:4] != b"\x47\0\x5d":
            return
        if message[4] == _MODE:  # the user entered or left the DAW preset
            self.midi.send("daw", sysex(_PADS_TO_NOTES, int(message[-2] == 0)))
            self._shown.clear()
            self._refresh.set()
        elif message[4] == _QUERY:
            self.midi.send("daw", sysex(_REPLY, 2))

    def _note(self, channel, number, velocity):
        """Remember where each note went, so that its end reaches the same place."""
        pad = number - _FIRST_PAD if channel == _PAD_CHANNEL else None
        if pad is not None and 0 <= pad < 16:
            self.app.pad(pad, velocity)
            self._refresh.set()
        elif velocity:
            self._sounding[number] = self.app.selected_track
            self.app.live_note(self._sounding[number], number, velocity)
        else:
            track = self._sounding.pop(number, None)
            if track is not None:
                self.app.live_note(track, number, 0)

    def _cc(self, role, number, value):
        if role in _CONTROL_ROLES:
            if number == _SHIFT:
                self._shift = value > 0
            elif number == _ENCODER:
                self.app.encoder(signed(value), self._shift)
            elif number in _KNOBS:
                self.app.knob(number - _KNOBS[0], signed(value))
            elif number in _BUTTONS:
                self._button(number, value > 0)
        elif number in (1, 64):
            self.app.wheel("mod" if number == 1 else "sustain", value)
        elif number in _KNOBS:
            self.app.knob(number - _KNOBS[0], signed(value))
        elif 70 <= number <= 77:  # the usual knob numbers of earlier models
            self.app.knob(number - 70, value, absolute=True)

    def _button(self, number, down):
        if down:
            self.app.press(_ACTIONS[_BUTTONS[number]][self._shift])
            self._refresh.set()

    # Learning: any message can be assigned to an action

    @staticmethod
    def _signature(message):
        kind = message[0] & 0xF0
        if kind == 0x80:
            kind = 0x90
        return f"{'cc' if kind == 0xB0 else 'note'}:{message[0] & 15}:{message[1]}"

    def learn(self, action):
        self._learning, self._heard = action, []

    @property
    def learning(self):
        return self._learning

    def _learn(self, message):
        if self._learning is None or message[0] & 0xF0 not in (0x90, 0xB0) or not message[2]:
            return False
        signature = self._signature(message)
        if self._learning.startswith("knob"):
            if not signature.startswith("cc"):
                return False
            # Endless knobs in relative mode only send values next to 0 and 128.
            self._heard.append((signature, message[2]))
            values = [v for s, v in self._heard if s == signature]
            if len(values) < 4:
                return True
            relative = all(v < 8 or v > 119 for v in values)
        else:
            relative = False
        action, self._learning = self._learning, None
        self.app.learned(signature, action, relative)
        return True

    def _custom(self, message):
        if message[0] & 0xF0 not in (0x80, 0x90, 0xB0):
            return False
        assigned = self.app.midi_map.get(self._signature(message))
        if not assigned:
            return False
        action, value = assigned["action"], message[2]
        if action.startswith("knob"):
            relative = assigned.get("relative", False)
            self.app.knob(int(action[4:]) - 1, signed(value) if relative else value, not relative)
        elif value and message[0] & 0xF0 != 0x80:
            self.app.press(action)
        return True

    # Output

    def _feedback(self):
        """Mirror the state on the controller, sending only what changed."""
        while True:
            self._refresh.wait(0.1)
            self._refresh.clear()
            if self.is_mpk:
                self._lights()
                self._display()

    def _send(self, key, *messages):
        if self._shown.get(key) != messages:
            self._shown[key] = messages
            for message in messages:
                self.midi.send("daw", message)

    def _lights(self):
        status = self.app.lights()
        for name, number in (("play", 76), ("record", 77), ("overdub", 78), ("loop", 74)):
            on = status[name]
            self._send(name, bytes((0xB0 | (_FULL if on else _HALF), number, 127 if on else 1)))
        colors = {"off": (_HALF, 0), "dim": (_HALF, _BLUE), "on": (_FULL, _BLUE),
                  "now": (_FULL, _GREEN), "queued": (_PULSE, _GREEN), "hit": (_FULL, _WHITE),
                  "muted": (_HALF, _RED), "drum": (_HALF, _AMBER)}
        for pad, state in enumerate(status["pads"]):
            channel, color = colors[state]
            self._send(f"pad{pad}", bytes((0x90 | channel, _FIRST_PAD + pad, color)))

    def _display(self):
        lines, knobs = self.app.controller_text()
        for n, text in enumerate(lines):
            text = plain(text)[:24].encode()
            self._send(f"line{n}", sysex(_DISPLAY_COLOR, n, _BLUE if n == 0 else 0),
                       sysex(_DISPLAY, 2, n, *text, 0))
        cells = [plain(name) for name, _ in knobs] + [plain(value) for _, value in knobs]
        self._send("knobs", sysex(_PARAMETERS, *"".join(c[:8].ljust(8) for c in cells).encode()))
