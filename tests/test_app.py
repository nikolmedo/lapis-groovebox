import json
import time
import unittest

from groovebox import i18n, model, paths
from groovebox.app import App, Refused
from groovebox.model import BAR, STEP

from .support import run, silent_app, tone


class Case(unittest.TestCase):
    def setUp(self):
        self.app = silent_app()
        self.addCleanup(self.app.close)

    def notes(self, track=0, pattern=0):
        return self.app.project["patterns"][pattern]["notes"][track]


class Playing(Case):
    def test_a_note_sounds_and_silence_does_not(self):
        self.app.do("play")
        self.assertLess(run(self.app, 0.5), 0.001)
        self.app.do("stop")
        self.app.do("note", tick=0, key=36)
        self.app.do("play")
        self.assertGreater(run(self.app, 0.3), 0.02)

    def test_patterns_change_when_the_current_one_ends(self):
        self.app.do("bpm", value=240)  # one bar lasts one second
        self.app.do("play")
        run(self.app, 0.5)
        self.app.do("pattern", pattern=3)
        run(self.app, 0.2)
        self.assertEqual(self.app.position()["pattern"], 0)
        run(self.app, 0.5)
        self.assertEqual(self.app.position()["pattern"], 3)

    def test_a_song_plays_in_order_and_stops_at_its_end(self):
        self.app.do("bpm", value=240)
        self.app.do("song", entries=[[2, 2], [5, 1]])
        self.app.do("toggle_mode")
        self.app.do("toggle_loop_song")
        self.app.do("play")
        seen = []
        for _ in range(3):
            run(self.app, 0.5)
            seen.append(self.app.position()["pattern"])
            run(self.app, 0.5)
        self.assertEqual(seen, [2, 2, 5])
        run(self.app, 0.3)
        self.assertFalse(self.app.engine.playing)

    def test_a_tempo_change_keeps_the_position(self):
        self.app.do("bpm", value=60)
        self.app.do("play")
        run(self.app, 1.03)  # playback starts 30 ms after the command
        before = self.app.position()["tick"]
        self.app.do("bpm", value=120)
        self.assertAlmostEqual(self.app.position()["tick"], before, delta=1)
        run(self.app, 0.5)
        self.assertAlmostEqual(self.app.position()["tick"], before + 96, delta=3)


class Recording(Case):
    def start(self):
        self.app.do("bpm", value=60)
        self.app.engine.count_in = False
        self.app.do("toggle_record")
        run(self.app, 0.03)

    def test_a_take_is_quantized_and_keeps_its_length(self):
        self.start()
        self.app.selected_track = 3
        run(self.app, 0.27)
        self.app.live_note(3, 60, 90)
        run(self.app, 0.5)
        self.app.live_note(3, 60, 0)
        (tick, key, velocity, length), = self.notes(3)
        self.assertEqual((tick, key, velocity), (STEP, 60, 90))
        self.assertAlmostEqual(length, 48, delta=3)

    def test_a_recorded_note_waits_for_the_next_pass(self):
        self.start()
        run(self.app, 0.2)
        scheduled, original = [], self.app.sampler.schedule_on
        self.app.sampler.schedule_on = lambda *a: (scheduled.append(a), original(*a))
        self.app.live_note(0, 36, 100)  # lands on 0.25 s, still ahead
        self.app.live_note(0, 36, 0)
        run(self.app, 1)
        self.assertEqual(scheduled, [])
        run(self.app, 3.2)
        self.assertEqual(len(scheduled), 1)

    def test_a_note_at_the_very_end_belongs_to_the_start(self):
        self.start()
        run(self.app, 3.95)
        self.app.live_note(0, 36, 100)
        self.assertEqual(self.notes()[0][0], 0)

    def test_one_undo_removes_a_whole_take(self):
        self.app.do("note", tick=0, key=38)
        self.start()
        for _ in range(3):
            run(self.app, 0.3)
            self.app.live_note(0, 36, 100)
        self.app.do("undo")
        self.assertEqual([n[1] for n in self.notes()], [38])

    def test_without_overdub_a_take_replaces_the_track(self):
        self.app.do("note", tick=0, key=38)
        self.app.engine.overdub = False
        self.start()
        run(self.app, 0.5)
        self.app.live_note(0, 36, 100)
        self.assertEqual([n[1] for n in self.notes()], [36])

    def test_the_count_in_lasts_one_bar(self):
        self.app.do("bpm", value=240)
        self.app.do("toggle_record")
        run(self.app, 0.5)
        self.assertTrue(self.app.position()["count_in"])
        run(self.app, 0.6)
        self.assertFalse(self.app.position()["count_in"])


class Editing(Case):
    def test_steps_toggle_and_undo(self):
        self.app.do("toggle_step", step=4, key=38)
        self.assertEqual(self.notes(), [[96, 38, 100, STEP]])
        self.app.do("toggle_step", step=4, key=38)
        self.assertEqual(self.notes(), [])
        self.app.do("undo")
        self.assertEqual(len(self.notes()), 1)
        self.app.do("undo")
        self.app.do("redo")
        self.assertEqual(len(self.notes()), 1)

    def test_doubling_repeats_the_notes(self):
        self.app.do("note", tick=0, key=36)
        self.app.do("double_pattern")
        self.assertEqual([n[0] for n in self.notes()], [0, BAR])

    def test_song_entries_cycle_and_go_away(self):
        self.app.do("song_append", pattern=1)
        for expected in (2, 4, 8):
            self.app.do("song_cycle", index=0)
            self.assertEqual(self.app.project["song"], [[1, expected]])
        self.app.do("song_cycle", index=0)
        self.assertEqual(self.app.project["song"], [])

    def test_bad_arguments_change_nothing(self):
        before = json.dumps(self.app.project)
        for command, arguments in (
                ("instrument", {"instrument": "ms:9:9"}), ("instrument", {"instrument": None}),
                ("param", {"param": "mute", "value": 1}), ("nope", {}), ("song", {"entries": 3}),
                ("load", {"name": "../x.json"}), ("delete", {"kind": "projects", "name": "a/b"})):
            with self.assertRaises(Refused):
                self.app.do(command, **arguments)
        self.assertEqual(json.dumps(self.app.project), before)

    def test_every_instrument_can_be_selected_and_sounds(self):
        import ctypes
        buffer = (ctypes.c_float * 9600)()
        silent = []
        for family in ("drums", "bass", "guitar", "keys", "strings", "brass", "winds", "lead"):
            for item in self.app.catalog.families[family]:
                self.app.do("instrument", track=1, instrument=item["id"])
                peak = 0
                for key in ((38,) if family == "drums" else (48, 60, 72)):
                    self.app.sampler.note_on(1, key, 110)
                for _ in range(3):
                    self.app.sampler.render(4800, buffer)
                    peak = max(peak, max(buffer))
                self.app.sampler.silence()
                self.app.sampler.render(4800, buffer)
                if peak < 0.001:
                    silent.append(item["name"])
        self.assertEqual(silent, [])


class Files(Case):
    def test_save_load_rename_delete(self):
        self.app.do("note", tick=0, key=36)
        self.app.do("save", name="Mi canción/../x")
        name = f"{self.app.project['name']}.json"
        self.assertIn(name, [f["name"] for f in paths.listing("projects")])
        self.app.do("new")
        self.assertEqual(self.notes(), [])
        self.app.do("load", name=name)
        self.assertEqual(len(self.notes()), 1)
        self.app.do("rename", kind="projects", name=name, new="Otra")
        self.assertEqual(self.app.project["name"], "Otra")
        self.app.do("delete", kind="projects", name="Otra.json")
        self.assertIsNone(paths.resolve("projects", "Otra.json"))

    def test_work_is_kept_when_the_app_closes(self):
        self.app.do("note", tick=0, key=41)
        self.app._autosave()
        other = App(audio=False)
        self.addCleanup(other.close)
        self.assertEqual(other.project["patterns"][0]["notes"][0][0][1], 41)

    def test_a_recording_becomes_two_instruments(self):
        source = paths.DATA / "tone.wav"
        tone(source)
        name = self.app.add_sample("Voz.wav", source, assign=True)
        self.assertEqual(self.app.project["tracks"][0]["instrument"], f"sample:{name}")
        self.app.sampler.note_on(0, 60, 110)
        self.assertGreater(run(self.app, 0.2), 0.1)
        self.app.do("instrument", instrument=f"slices:{name}")
        self.app.sampler.silence()
        run(self.app, 0.1)
        self.app.sampler.note_on(0, 40, 110)
        self.assertGreater(run(self.app, 0.05), 0.1)
        with self.assertRaises(Refused):
            self.app.do("rename", kind="samples", name=name, new="b")
        self.app.do("delete", kind="samples", name=name)
        self.app.sampler.note_on(0, 60, 110)  # falls back to a piano
        self.assertGreater(run(self.app, 0.2), 0.005)

    def test_silence_is_not_a_sample(self):
        source = paths.DATA / "silence.wav"
        tone(source, level=0)
        with self.assertRaises(Refused):
            self.app.add_sample("x", source)
        self.assertEqual(paths.listing("samples"), [])


class Pads(Case):
    def test_pads_play_the_first_kit_from_another_track(self):
        self.app.selected_track = 2
        self.app.engine.count_in = False
        self.app.do("toggle_record")
        run(self.app, 0.1)
        self.app.pad(1, 100)
        self.app.pad(1, 0)
        self.assertEqual(self.notes(0)[0][1], 38)

    def test_step_mode_writes_steps(self):
        self.app.do("pad_mode", mode="steps")
        self.app.pad(4, 77)
        self.assertEqual(self.notes(), [[96, 36, 77, STEP]])
        self.assertEqual(self.app.lights()["pads"][4], "on")


class Translations(unittest.TestCase):
    def test_every_language_has_every_text(self):
        base = i18n.TABLES["en"]
        for code, table in i18n.TABLES.items():
            self.assertEqual(set(table), set(base), code)
            for key, text in table.items():
                self.assertEqual(text.count("{"), base[key].count("{"), f"{code} {key}")

    def test_texts_the_code_uses_exist(self):
        import re
        from pathlib import Path

        folder = Path(i18n.__file__).parent
        used = set(re.findall(r'(?:Refused|notify|\.t|\bt)\("([a-z_]+)"[,)]', "".join(
            p.read_text() for p in (*folder.glob("*.py"), folder / "web/app.js"))))
        used |= set(re.findall(r'data-(?:t|label)="(\w+)"', (folder / "web/index.html").read_text()))
        self.assertGreater(len(used), 60)
        self.assertEqual(sorted(k for k in used if k not in i18n.TABLES["en"]), [])
