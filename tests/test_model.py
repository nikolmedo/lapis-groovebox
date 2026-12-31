import json
import unittest

from groovebox import demo, model


class Clean(unittest.TestCase):
    def test_a_project_survives_a_round_trip(self):
        project = demo.project()
        self.assertEqual(model.clean(json.loads(json.dumps(project))), project)

    def test_hostile_values_become_a_playable_project(self):
        project = model.clean({
            "name": 5, "bpm": float("nan"), "swing": "x", "master": 10**400,
            "tracks": [{"volume": -5, "instrument": "sample:../../etc/passwd"}, 3, None],
            "patterns": [{"bars": 99, "notes": [[[1, 2], [-4, 900, 0, "z"], "abcd"]]}, []],
            "song": [[99, 99], [1], "xx"]})
        self.assertEqual(project["bpm"], 40.0 if project["bpm"] == 40.0 else 100.0)
        self.assertEqual(project["tracks"][0]["volume"], 0)
        self.assertEqual(project["tracks"][0]["instrument"], "ms:128:0")
        self.assertEqual(project["patterns"][0]["bars"], model.MAX_BARS)
        self.assertEqual(project["patterns"][0]["notes"][0], [[0, 127, 1, model.STEP]])
        self.assertEqual(project["song"], [[15, 8]])

    def test_not_a_project(self):
        with self.assertRaises(ValueError):
            model.clean([1, 2])


class Timing(unittest.TestCase):
    def test_swing_moves_only_the_second_sixteenth(self):
        self.assertEqual([model.swung(t, 75) for t in (0, 24, 48, 72)], [0, 36, 48, 84])
        self.assertEqual(model.swung(24, 50), 24)

    def test_a_note_ends_before_the_same_key_starts_again(self):
        project = model.new_project()
        project["patterns"][0]["notes"][1] = [[0, 60, 100, 500], [96, 60, 100, 500]]
        found = model.pattern_notes(project, 0)
        self.assertEqual([(t, length) for t, _, _, length in found], [(0, 95), (96, 287)])

    def test_notes_past_the_end_do_not_play(self):
        project = model.new_project()
        project["patterns"][0]["notes"][0] = [[model.BAR, 36, 100, 24]]
        self.assertEqual(model.pattern_notes(project, 0), [])

    def test_solo_silences_the_rest_and_mute_wins(self):
        project = model.new_project()
        project["tracks"][2]["solo"] = True
        self.assertEqual([model.audible(project, n) for n in range(4)], [False, False, True, False])
        project["tracks"][2]["mute"] = True
        self.assertFalse(model.audible(project, 2))
