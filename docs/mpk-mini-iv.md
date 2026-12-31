# The MPK mini IV as a control surface

The controller offers four MIDI inputs over USB. ALSA cuts their names at 31 characters, so
the app looks for `DAW`, `Plugin` and `Softw` in them.

| Port | Carries |
|---|---|
| MIDI Port | Keys, pads, wheels, sustain |
| DAW Port | Buttons, knobs and encoder in the DAW preset; lights and display |
| Plugin Port | The same in the Plugin preset |
| Software Control Port | The same in the user presets |

## Messages from the controller

| Control | Message |
|---|---|
| Pads 1-16 | Notes 36-51, channel 10 |
| Knobs 1-8 | CC 24-31, relative (two's complement) |
| Encoder / press | CC 14, relative / CC 13 |
| SHIFT | CC 17 |
| Undo, Loop, Play, Record, Overdub | CC 73, 74, 76, 77, 78 |
| - / + / Tap | CC 80 / 81 / 82 |

Buttons send 127 when pressed and 0 when released.

## Messages to the controller

Lights use the message's channel as brightness (1 half, 7 full, 11 pulsing). A pad takes a note
whose velocity is the color; a button takes its own CC.

SysEx is `F0 47 00 5D <command> <size, 2 bytes of 7 bits> <data> F7`:

| Command | Data |
|---|---|
| 16 | A display line: `02 <line 0-2> <ASCII text> 00` |
| 17 | A display line's color: `<line> <color>` |
| 29 | Knob labels: eight names and then eight values, 8 characters each |
| 25, 28 | The controller asks who draws its display, and the answer |
| 45 | The preset in use; 0 is DAW |
| 46 | `01` sends the pads to the MIDI Port |

## Sources and verification

The mapping comes from Akai's
[user guide](https://cdn.inmusicbrands.com/akai/mpk-mini-4/MPK%20mini%20IV%20-%20User%20Guide%20-%20v1.1.pdf),
the Ableton Live and [Rosegarden](https://github.com/tedfelix/rosegarden-official) integrations,
and the [open-mpk4](https://github.com/giusmarci/open-mpk4) hardware notes.

Checked on a real unit: port names, identity, preset query, display query
and keys.
