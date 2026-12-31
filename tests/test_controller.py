import unittest

from groovebox.mpk import signed, sysex

from .support import silent_app


class Controller(unittest.TestCase):
    def setUp(self):
        self.app = silent_app()
        self.addCleanup(self.app.close)
        self.handle = self.app.controller.handle

    def press(self, number, role="daw"):
        self.handle(role, bytes((0xB0, number, 127)))
        self.handle(role, bytes((0xB0, number, 0)))

    def test_transport_and_shift(self):
        self.press(76)
        self.assertTrue(self.app.engine.playing)
        self.press(76)
        self.assertFalse(self.app.engine.playing)
        self.press(81)
        self.assertEqual(self.app.selected_track, 1)
        self.handle("daw", b"\xb0\x11\x7f")
        self.press(81)
        self.handle("daw", b"\xb0\x11\x00")
        self.assertEqual((self.app.selected_track, self.app.engine.pattern), (1, 1))

    def test_relative_knobs(self):
        self.assertEqual([signed(v) for v in (1, 63, 64, 127)], [1, 63, -64, -1])
        self.app.page = "tone"
        self.handle("daw", b"\xb0\x1a\x05")  # third knob: cutoff
        self.assertEqual(self.app.project["tracks"][0]["cutoff"], 69)
        self.app.page = "mix"
        self.handle("daw", b"\xb0\x1a\x7e")
        self.assertEqual(self.app.project["tracks"][2]["volume"], 94)

    def test_the_same_message_on_two_ports_counts_once(self):
        self.app.do("pad_mode", mode="steps")
        self.handle("midi", b"\x99\x24\x64")
        self.handle("daw", b"\x99\x24\x64")
        self.assertEqual(len(self.app.pattern_notes()), 1)

    def test_a_held_note_ends_on_the_track_where_it_started(self):
        ended = []
        self.app.sampler.note_off = lambda *a: ended.append(a)
        self.app.selected_track = 1
        self.handle("midi", b"\x90\x3c\x50")
        self.app.selected_track = 2
        self.handle("midi", b"\x80\x3c\x00")
        self.assertEqual(ended, [(17, 60)])

    def test_learning_tells_relative_knobs_from_absolute_ones(self):
        self.app.do("learn", action="knob1")
        for value in (1, 1, 2, 1):
            self.handle("midi", bytes((0xB0, 50, value)))
        self.app.do("learn", action="knob2")
        for value in (40, 41, 42, 43):
            self.handle("midi", bytes((0xB0, 51, value)))
        self.assertTrue(self.app.midi_map["cc:0:50"]["relative"])
        self.assertFalse(self.app.midi_map["cc:0:51"]["relative"])
        self.handle("midi", bytes((0xB0, 51, 33)))
        self.assertEqual(self.app.project["tracks"][1]["volume"], 33)

    def test_sysex_length(self):
        self.assertEqual(sysex(16, *range(3)), bytes.fromhex("f047005d100003000102f7"))
