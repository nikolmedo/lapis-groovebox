# Development

The app is plain Python with no packages to install. System libraries are used through
`ctypes`, because the device has no compiler and no pip.

## Structure

| File | Role |
|---|---|
| `app.py` | The commands. The display, the controller and the web all call `App.do()` |
| `model.py` | The song as plain dictionaries, and what is valid in it |
| `engine.py` | Transport, sequencer and live recording |
| `fluid.py` | The sampler, over `libfluidsynth` |
| `catalog.py` | Instrument families and drum pads |
| `render.py` | Offline export, in its own process |
| `audio.py`, `sf2.py` | PipeWire recording, and turning a recording into an instrument |
| `midi.py`, `mpk.py` | ALSA sequencer access, and the controller's behavior |
| `screen.py`, `draw.py`, `window.py` | The pages, the 1-bit canvas and the system's window protocol |
| `updates.py` | Finds, installs and starts new releases |
| `web.py`, `web/` | The panel's server and page |

`draw.py` and `window.py` are copies from Lapis Launcher; `window.py` adds `wake()`.

## Timing

Notes are never played at the moment Python decides to. `engine.py` hands them, 80 ms ahead,
to FluidSynth's sequencer, whose clock advances with the audio it renders. Live notes skip that
path and sound at once. Each track has two channels, one for sequenced notes and one for live
ones, so they do not cut each other.

One reentrant lock, `App.lock`, protects the song. Slow work, such as exporting or processing a
sample, must stay outside it: the sequencer needs it every 25 ms.

## Tests

```sh
python3 -m unittest
```

They need no display, sound card or controller, and use temporary folders. To look at a page:

```sh
python3 -m groovebox --snapshot steps steps.png
```

## Translations

Each language is one file in `groovebox/locales/`. To add one, copy `en.json` to, for example,
`fr.json` and translate the values, starting with `language_name`. It then appears on the
display and in the web panel. The tests check that every file has all the texts.

Keep display texts short. The controller's own display shows them without accents.

## Adding a command

Write `op_<name>` in `app.py`. It is then available to the web as
`POST /api/do {"do": "<name>", ...}`, so check its arguments. Call `self._checkpoint()` before
changing the song and `self._edited()` after it. Raise `Refused("<text key>")` for anything the
user should be told.

## Releases

Run the **Release** workflow on GitHub and choose which part of the version to raise. It runs the
tests, builds `lapis-groovebox-X.Y.Z.tar.gz` and publishes it; devices find it at their next check.
The version is the release's tag: the workflow writes it to `groovebox/VERSION` inside the package,
and a checkout asks git. Never commit that file.

The launcher starts the checkout, which replaces itself with the newest version in
`~/.local/share/lapis-groovebox/versions`. Older versions therefore start newer ones: keep accepting
every existing command-line option, keep `--version` printing only the number, and keep the
package's name and layout. Songs saved by older versions must still open.

A checkout older than the installed version does not run your changes: use `--no-update`.
