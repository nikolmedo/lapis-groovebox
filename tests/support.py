import ctypes
import math
import struct
import wave

from groovebox import model
from groovebox.app import App
from groovebox.fluid import RATE


def silent_app():
    """An app with an empty song whose clock only advances with `run`."""
    app = App(audio=False)
    app.engine.latency = 0
    app._set_project(model.new_project("test"))
    app._undo.clear()
    return app


def run(app, seconds, step=0.01):
    """Render audio as the sound card would, and return its peak level."""
    frames = round(RATE * step)
    buffer, peak = (ctypes.c_float * (frames * 2))(), 0
    for _ in range(round(seconds / step)):
        with app.lock:
            if app.engine.playing:
                app.engine._schedule()
        app.sampler.render(frames, buffer)
        peak = max(peak, max(buffer))
    return peak


def tone(path, seconds=1.0, silence=0.5, level=0.1, frequency=440):
    """A quiet tone with silence on both sides."""
    quiet = bytes(2 * round(RATE * silence))
    sound = b"".join(struct.pack("<h", round(32767 * level * math.sin(
        2 * math.pi * frequency * n / RATE))) for n in range(round(RATE * seconds)))
    with wave.open(str(path), "wb") as out:
        out.setparams((1, 2, RATE, 0, "NONE", ""))
        out.writeframes(quiet + sound + quiet)
