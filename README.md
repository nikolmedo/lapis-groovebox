# Lapis Groovebox

A groovebox for the [PamirAI Lapis One](https://pamir.ai) and the Akai MPK mini IV: play,
sequence, sample and export songs from the device's 400x240 display, the controller, or a
browser on the same network.

![The step sequencer on the device](docs/steps.png)

## Features

- **More than 450 sampled instruments:** drum kits, basses, guitars, pianos, organs, strings,
  brass, winds, synths, mallets and percussion.
- **Eight tracks and sixteen patterns** of one to eight bars, with swing, mute, solo, and
  live recording with quantize, overdub, count-in and undo.
- **Eight sound controls per track:** volume, pan, cutoff, resonance, attack, release, reverb
  and chorus.
- **Song mode** that chains patterns.
- **Microphone:** record a sound and play it across the keys, or cut into 16 slices on the
  pads. You can also record the mix together with your voice.
- **Export** to WAV, MP3, FLAC, MIDI or separate tracks.
- **Web panel** with the same controls plus a piano roll, and all your files to download.
- **English and Spanish.** One file adds [another language](docs/development.md#translations).
- **Updates:** new releases are downloaded for you, and open when you accept.
- **No dependencies:** only Python, FluidSynth, PipeWire and ffmpeg, which ship with the device.

## Installation

```sh
git clone https://github.com/nikolmedo/lapis-groovebox ~/git/LapisGroovebox
~/git/LapisGroovebox/install.sh
```

This downloads the two [SoundFonts](#sounds) (250 MB) and adds Groovebox to
[Lapis Launcher](https://github.com/nikolmedo/lapis-launcher). Without the SoundFonts it
still works, with the small set of sounds that comes with the system.

To run it without the launcher: `python3 -m groovebox`. Add `--headless` to use only the web
panel and the controller, or `--no-update` to run this copy of the code and never look for updates.

## On the device

| Button | On the tabs | Inside a page |
|---|---|---|
| Left / right | Change page | Move |
| Up / down | Down enters the page | Move, or change the value |
| A | Enter the page | Choose |
| B | System app switcher | Back to the tabs |
| Fingerprint | Play / stop | Play / stop |

| Page | What it is for |
|---|---|
| MIX | Volume and mute of the eight tracks |
| STEPS | Step sequencer for kits, piano roll for the rest |
| TONE | The eight sound controls of the selected track |
| SOUND | Choose the instrument; play the keys while you browse |
| SONG | Choose a pattern, and chain patterns into a song |
| FILES | Save, open, record, sample and export |
| SETUP | Tempo, swing, quantize, pads, language, and the web panel's address and code |

## On the MPK mini IV

Connect it by USB, before or after opening the app, and use its **DAW** preset (the
PLUGIN/DAW button lit red).

| Control | Action | With SHIFT |
|---|---|---|
| Keys | Play the selected track | |
| Pads | Depend on the pad mode, see below | |
| Knobs | On MIX, the eight volumes; elsewhere, the eight sound controls | |
| Encoder | Move inside the page | Change page |
| Encoder press | Choose | Next pad mode |
| - / + | Previous / next track | Previous / next pattern |
| Play | Play / stop | Start again |
| Record | Record / stop recording | Next quantize value |
| Overdub | Add to the track or replace it | |
| Loop | Pattern / song mode | |
| Undo | Undo | Redo |
| Tap | Tap tempo | Metronome |

| Pad mode | Bank A | Bank B |
|---|---|---|
| Play | Drums 1-8 | Drums 9-16 |
| Steps | Steps 1-8 of the last drum played | Steps 9-16 |
| Tracks | Select a track | Mute a track |
| Patterns | Patterns 1-8 | Patterns 9-16 |

Any other MIDI keyboard also works. Assign its buttons and knobs in the web panel, under
Setup. Technical details are in [docs/mpk-mini-iv.md](docs/mpk-mini-iv.md).

## Web panel

Open the address shown on the SETUP page and type the six-digit code next to it. The code is
needed because the panel can record with the microphone. The connection is plain HTTP, so use
it on a network you trust.

![The web panel](docs/web.png)

## Your files

Everything is in `~/.local/share/lapis-groovebox`: `projects`, `recordings`, `exports` and
`samples`. The song in progress is saved by itself every few seconds and comes back the next
time; **Save** gives it a name.

## Updates

Groovebox looks for a new [release](https://github.com/nikolmedo/lapis-groovebox/releases) when
it starts and then once a day, while it is on screen. It downloads the new version, verifies it
and asks whether to restart, but never while something is playing, recording or exporting:

- **A**, or pressing the controller's encoder, opens the new version.
- **B or the fingerprint button** leaves it for later. It asks again at the next daily check, and
  the new version also opens the next time you start the app.

To check at any time, use **Updates** on the SETUP page or in the web panel's Setup.

Versions are kept in `~/.local/share/lapis-groovebox/versions`, so your git checkout is never
modified, and your songs are not touched. A version that fails to start three times is skipped.

## Sounds

| SoundFont | Shown as | License |
|---|---|---|
| [MuseScore General](https://ftp.osuosl.org/pub/musescore/soundfont/MuseScore_General/) | A | MIT |
| [GeneralUser GS](https://github.com/mrbumpy409/GeneralUser-GS) by S. Christian Collins | B | [GeneralUser GS 2.0](https://github.com/mrbumpy409/GeneralUser-GS/blob/main/documentation/LICENSE.txt), free for any music |

They are downloaded by the installer and are not part of this repository.

## Development

See [docs/development.md](docs/development.md). The code is under the [MIT license](LICENSE).
