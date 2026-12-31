import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path

from groovebox import demo, render
from groovebox.model import BAR, song_order


def duration(path):
    return float(subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
         str(path)], capture_output=True, text=True, check=True).stdout)


class Export(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.song = demo.project()

    def test_audio_has_the_right_length_and_level(self):
        for kind in ("wav", "mp3", "flac"):
            out = self.folder / f"a.{kind}"
            render.export(self.song, [1], kind, out)
            music = 4 * 4 * 60 / 94
            self.assertGreater(duration(out), music)
            self.assertLess(duration(out), music + 10)
        report = subprocess.run(
            ["ffmpeg", "-i", self.folder / "a.wav", "-af", "volumedetect", "-f", "null", "-"],
            capture_output=True, text=True).stderr
        self.assertAlmostEqual(float(report.split("max_volume: ")[1].split()[0]), -1, delta=0.2)
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()),
                         ["a.flac", "a.mp3", "a.wav"])

    def test_stems_share_one_length(self):
        out = self.folder / "s.zip"
        render.export(self.song, [0], "stems", out)
        with zipfile.ZipFile(out) as archive:
            sizes = [i.file_size for i in archive.infolist()]
        self.assertEqual(len(sizes), 3)
        self.assertEqual(len(set(sizes)), 1)

    def test_midi_reads_back(self):
        out = self.folder / "m.mid"
        order = song_order(self.song)
        render.export(self.song, order, "mid", out)
        data = out.read_bytes()
        self.assertEqual(data[:4], b"MThd")
        tracks, position = 0, 14
        while position < len(data):
            self.assertEqual(data[position:position + 4], b"MTrk")
            position += 8 + int.from_bytes(data[position + 4:position + 8], "big")
            tracks += 1
        self.assertEqual(position, len(data))
        self.assertEqual(tracks, int.from_bytes(data[10:12], "big"))

    def test_the_song_repeats_its_patterns(self):
        order = song_order(self.song)
        self.assertEqual(order, [0, 1, 1, 2, 2, 1, 2, 2, 3])
        self.assertEqual(render.timeline(self.song, order)[1], len(order) * 4 * BAR)
