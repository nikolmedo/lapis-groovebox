"""MIDI through the ALSA sequencer, with hot-plugging and no dependencies."""

import ctypes as C
import re
import struct
import threading

_P, _I, _S = C.c_void_p, C.c_int, C.c_char_p
_lib = C.CDLL("libasound.so.2")
for _name, _args in {
        "snd_seq_open": (C.POINTER(_P), _S, _I, _I),
        "snd_seq_close": (_P,), "snd_seq_client_id": (_P,),
        "snd_seq_set_client_name": (_P, _S),
        "snd_seq_create_simple_port": (_P, _S, C.c_uint, C.c_uint),
        "snd_seq_connect_from": (_P, _I, _I, _I), "snd_seq_connect_to": (_P, _I, _I, _I),
        "snd_seq_event_input": (_P, C.POINTER(_P)),
        "snd_seq_event_output_direct": (_P, _P)}.items():
    getattr(_lib, _name).argtypes = _args

_READ, _WRITE, _SUBS_READ, _SUBS_WRITE = 1, 2, 32, 64
_DUPLEX, _MIDI_GENERIC = 3, 2 | 1 << 20
_SUBSCRIBERS, _DIRECT, _VARIABLE = 254, 253, 1 << 2
_NOTE_ON, _NOTE_OFF, _KEY_PRESS, _CC, _PROGRAM, _PRESSURE, _BEND = 6, 7, 8, 10, 11, 12, 13
_SYSEX, _CLOCK, _START, _STOP = 130, 36, 30, 32
_SYSTEM_CLIENTS = {0, 14}
_CLIENT_LINE = re.compile(r'Client\s+(\d+) : "(.*)" \[(\w+)')
_PORT_LINE = re.compile(r'\s+Port\s+(\d+) : "(.*)" \(([^)]*)\)')


def hardware_ports():
    """[(client, port, client name, port name, can be read, can be written)]"""
    found, client = [], None
    try:
        with open("/proc/asound/seq/clients") as source:
            lines = source.readlines()
    except OSError:
        return []
    for line in lines:
        if match := _CLIENT_LINE.match(line):
            number, name, kind = int(match[1]), match[2], match[3]
            usable = number not in _SYSTEM_CLIENTS and (kind == "Kernel" or "MPK" in name)
            client = (number, name) if usable else None
        elif client and (match := _PORT_LINE.match(line)):
            flags = match[3]
            found.append((client[0], int(match[1]), client[1], match[2],
                          "R" in flags, "W" in flags))
    return found


def role(port_name):
    """What a port carries, from its name: `midi` for notes, the others for controls.

    ALSA cuts names at 31 characters, so "Software Control Port" arrives as "Softwar".
    """
    lowered = port_name.lower()
    for word, name in (("daw", "daw"), ("plugin", "plugin"), ("softw", "software"),
                       ("din p", "din")):
        if word in lowered:
            return name
    return "midi"


class Midi:
    """Listens to every connected controller.

    `handler(role, message)` receives `message` as bytes: a channel message, or a
    complete SysEx. `changed(names)` is called when devices come and go.
    """

    def __init__(self, handler, changed):
        self._handler, self._changed = handler, changed
        self._seq = _P()
        if _lib.snd_seq_open(C.byref(self._seq), b"default", _DUPLEX, 0) < 0:
            raise RuntimeError("the ALSA sequencer is not available")
        _lib.snd_seq_set_client_name(self._seq, b"Lapis Groovebox")
        self._in = _lib.snd_seq_create_simple_port(
            self._seq, b"in", _WRITE | _SUBS_WRITE, _MIDI_GENERIC)
        # One output per role, so that messages reach only the port they are meant for.
        self._out = {name: _lib.snd_seq_create_simple_port(
            self._seq, name.encode(), _READ | _SUBS_READ, _MIDI_GENERIC)
            for name in ("midi", "daw", "software")}
        self._roles, self._sysex = {}, {}
        self.devices = []
        self._lock = threading.Lock()
        self._closed = threading.Event()
        for target in (self._read, self._watch):
            threading.Thread(target=target, name="midi", daemon=True).start()

    def close(self):
        self._closed.set()

    def _watch(self):
        while True:
            self._scan()
            if self._closed.wait(1.0):
                return

    def _scan(self):
        ports = hardware_ports()
        current = {(p[0], p[1]): role(p[3]) for p in ports}
        for client, port, _, _, readable, writable in ports:
            if (client, port) in self._roles:
                continue
            kind = current[(client, port)]
            if readable:
                _lib.snd_seq_connect_from(self._seq, self._in, client, port)
            if writable and kind in self._out:
                _lib.snd_seq_connect_to(self._seq, self._out[kind], client, port)
        appeared = set(current) != set(self._roles)
        self._roles = current
        if appeared:
            self.devices = sorted({p[2] for p in ports})
            self._changed(self.devices)

    def _read(self):
        pointer = _P()
        while not self._closed.is_set():
            if _lib.snd_seq_event_input(self._seq, C.byref(pointer)) < 0 or not pointer.value:
                continue  # an overrun: the next call carries on
            raw = C.string_at(pointer, 28)
            source = (raw[12], raw[13])
            message = self._decode(raw, source)
            if message:
                try:
                    self._handler(self._roles.get(source, "midi"), message)
                except Exception as error:  # a bad message must not silence the keyboard
                    print("midi:", repr(error), flush=True)

    def _decode(self, raw, source):
        kind, data = raw[0], raw[16:28]
        channel = data[0] & 15
        if kind == _NOTE_ON:
            return bytes((0x90 | channel, data[1], data[2]))
        if kind == _NOTE_OFF:
            return bytes((0x80 | channel, data[1], data[2]))
        if kind in (_CC, _PROGRAM, _BEND):
            number, value = struct.unpack_from("<Ii", data, 4)
            if kind == _CC:
                return bytes((0xB0 | channel, number & 127, value & 127))
            if kind == _PROGRAM:
                return bytes((0xC0 | channel, value & 127))
            value += 8192
            return bytes((0xE0 | channel, value & 127, value >> 7 & 127))
        if kind == _SYSEX:
            length, address = struct.unpack("<IQ", data)
            part = self._sysex.pop(source, b"") + C.string_at(address, min(length, 4096))
            if part.endswith(b"\xf7"):
                return part
            if len(part) < 4096:
                self._sysex[source] = part
        return None

    def send(self, target, message):
        """Send a channel message, a SysEx or a clock byte to every port with that role."""
        status, held = message[0], None
        if status == 0xF0:
            held = C.create_string_buffer(message, len(message))
            kind, flags = _SYSEX, _VARIABLE
            data = struct.pack("<IQ", len(message), C.addressof(held))
        elif status in (0xF8, 0xFA, 0xFC):
            kind = {0xF8: _CLOCK, 0xFA: _START, 0xFC: _STOP}[status]
            flags, data = 0, bytes(12)
        elif status & 0xF0 in (0x90, 0x80):
            kind, flags = (_NOTE_ON if status & 0xF0 == 0x90 else _NOTE_OFF), 0
            data = bytes((status & 15, message[1], message[2])) + bytes(9)
        else:
            kind, flags = _CC, 0
            data = struct.pack("<B3xIi", status & 15, message[1], message[2])
        event = struct.pack("<BBBB8xBBBB", kind, flags, 0, _DIRECT,
                            0, self._out[target], _SUBSCRIBERS, 0) + data
        with self._lock:
            _lib.snd_seq_event_output_direct(self._seq, C.create_string_buffer(event, 28))
