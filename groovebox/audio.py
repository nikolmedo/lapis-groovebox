"""Recording through PipeWire: the clean mix, the built-in microphone, or both."""

import os
import re
import signal
import subprocess
import time

from . import sf2

NODE = "lapis-groovebox"
_RECORDER = "lapis-groovebox-recorder"
SOURCES = ("mix", "mix_mic", "mic")
MAX_SAMPLE_SECONDS = 30
_QUIETEST = -36.0  # dB; an empty room peaks near -42


def _output(*command):
    try:
        return subprocess.run(command, capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _ports(direction, node):
    return [p for p in _output("pw-link", direction).split("\n") if p.startswith(node + ":")]


def microphone():
    """Node name of the default input, which is the built-in microphone array."""
    found = re.search(r'node\.name = "([^"]+)"', _output("wpctl", "inspect",
                                                         "@DEFAULT_AUDIO_SOURCE@"))
    return found.group(1) if found else None


class Recorder:
    """One recording at a time."""

    def __init__(self):
        self._process = self.path = self.source = None
        self.started = 0.0

    @property
    def active(self):
        return self._process is not None and self._process.poll() is None

    @property
    def seconds(self):
        return time.monotonic() - self.started if self.active else 0.0

    def start(self, path, source):
        """Record `source` into `path`. Raises RuntimeError if nothing could be connected."""
        if self.active:
            raise RuntimeError("already recording")
        nodes = [NODE] if source != "mic" else []
        if source != "mix":
            nodes.append(microphone())
            if nodes[-1] is None:
                raise RuntimeError("no microphone")
        self._process = subprocess.Popen(
            ["pw-record", "--target", "0", "-P", f"{{ node.name = {_RECORDER} }}",
             "--rate", "48000", "--channels", "2", "--format", "s16", str(path)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.path, self.source, self.started = path, source, time.monotonic()
        inputs, deadline = [], time.monotonic() + 3
        while len(inputs) < 2 and time.monotonic() < deadline and self.active:
            time.sleep(0.03)
            inputs = _ports("-i", _RECORDER)
        linked = 0
        for node in nodes:
            outputs = _ports("-o", node)
            for n, target in enumerate(inputs if outputs else []):
                linked += subprocess.run(
                    ["pw-link", outputs[min(n, len(outputs) - 1)], target],
                    capture_output=True, timeout=5).returncode == 0
        if linked < 2 * len(nodes):
            self.stop()
            path.unlink(missing_ok=True)
            raise RuntimeError("could not connect the recorder")
        self.started = time.monotonic()

    def stop(self):
        """Finish the file and return its path."""
        process, self._process = self._process, None
        if process and process.poll() is None:
            process.send_signal(signal.SIGINT)
            try:
                process.wait(5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        return self.path


def _filter(source, target, filters):
    return subprocess.run(
        ["ffmpeg", "-v", "info", "-hide_banner", "-nostdin", "-y",
         "-protocol_whitelist", "file,pipe", "-t", "120", "-i", str(source), "-vn",
         "-af", filters, "-ac", "1", "-ar", "48000", "-c:a", "pcm_s16le", "-f", "wav",
         str(target)], capture_output=True, text=True, timeout=60)


def make_sample(source, target, font):
    """Clean up a recording and build its instrument.

    Removes rumble and the silence at both ends, and raises it to full level.
    Raises ValueError when there is nothing usable in it.
    """
    trim = "silenceremove=start_periods=1:start_threshold=-50dB:start_silence=0.01"
    first = target.with_name(f".{target.name}.1")
    second = target.with_name(f".{target.name}.2")
    limit = f"atrim=duration={MAX_SAMPLE_SECONDS}"
    try:
        result = _filter(source, first, f"highpass=f=50,{trim},areverse,{trim},areverse,{limit},"
                                        "volumedetect")
        peak = re.search(r"max_volume: (-?[\d.]+) dB", result.stderr)
        if result.returncode or not peak or float(peak.group(1)) < _QUIETEST:
            raise ValueError("no usable sound")
        result = _filter(first, second, f"volume={min(45.0, -1 - float(peak.group(1))):.1f}dB")
        if result.returncode:
            raise ValueError("no usable sound")
        try:
            sf2.build(second, font)
        except (OSError, EOFError) as error:
            raise ValueError(str(error)) from error
        os.replace(second, target)
    finally:
        first.unlink(missing_ok=True)
        second.unlink(missing_ok=True)
