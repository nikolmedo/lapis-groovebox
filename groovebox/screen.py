"""The 400x240 display: seven pages that the device's buttons and the controller share.

Focus is either on the tabs or inside a page. Left and right move between tabs, down
or A enters the page, and B goes back. The controller's encoder acts inside the page
and, with SHIFT, changes it.
"""

import time

from . import __version__, i18n, updates
from .app import PAD_MODES
from .catalog import FAMILIES, is_kit
from .draw import Canvas, Font
from .model import BAR, MAX_BARS, PARAMS, PATTERNS, QUANTIZE, STEP, TRACKS, audible

_LEFT, _RIGHT, _TOP, _BOTTOM = 6, 394, 46, 213
_WIDTH = _RIGHT - _LEFT
_KEYS = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
_ACCIDENTALS = {1, 3, 6, 8, 10}
_SWIPE_AFTER_BUTTON = 0.4
_ASK_AFTER = 1.5  # seconds without input before asking about an update
_ASK_GUARD = 0.7  # and the time to notice the question before an answer counts

small = Font("LiberationSans-Regular.ttf", 11)
body = Font("LiberationSans-Regular.ttf", 13)
strong = Font("LiberationSans-Bold.ttf", 13)
label = Font("LiberationSans-Bold.ttf", 11)
number = Font("LiberationSans-Bold.ttf", 18)


def key_name(key):
    return f"{_KEYS[key % 12]}{key // 12 - 1}"


def centered(canvas, x, width, baseline, text, font, ink=True):
    text = font.fit(text, width)
    canvas.text(x + (width - font.width(text)) // 2, baseline, text, font, ink)


def dither(canvas, x, y, w, h, step=2):
    """A grey area."""
    for row in range(y, y + h):
        for column in range(x + (row % step), x + w, step):
            canvas.rect(column, row, 1, 1)


class Page:
    name = ""
    horizontal = False  # whether the encoder moves sideways

    def __init__(self, app):
        self.app = app

    def key(self, name):
        """Handle an input. False lets the focus go back to the tabs."""
        return False

    def draw(self, canvas, focused):
        raise NotImplementedError


class Mix(Page):
    name, horizontal = "mix", True

    def key(self, name):
        app = self.app
        if name in ("left", "right"):
            app.press("next_track" if name == "right" else "previous_track")
        elif name in ("up", "down"):
            volume = app.project["tracks"][app.selected_track]["volume"]
            app.press("param", param="volume", value=volume + (5 if name == "up" else -5))
        elif name == "a":
            app.press("mute")
        else:
            return False
        return True

    def draw(self, canvas, focused):
        app, width = self.app, _WIDTH // TRACKS
        for n, track in enumerate(app.project["tracks"]):
            x, chosen = _LEFT + n * width, n == app.selected_track
            if chosen:
                canvas.rect(x, _TOP, width - 4, 17)
                if focused:
                    canvas.frame(x - 2, _TOP - 2, width, 134)
            centered(canvas, x, width - 4, _TOP + 13, str(n + 1), strong, not chosen)
            top, height = _TOP + 22, 84
            canvas.frame(x + 6, top, 14, height)
            filled = (height - 4) * track["volume"] // 127
            if audible(app.project, n):
                canvas.rect(x + 8, top + height - 2 - filled, 10, filled)
            else:
                dither(canvas, x + 8, top + height - 2 - filled, 10, filled)
            level = round((height - 4) * app.engine.level(n))
            canvas.rect(x + 26, top + height - 2 - level, 8, level)
            canvas.rect(x + 26, top + height - 1, 8, 1)
            flag = "mute" if track["mute"] else "solo" if track["solo"] else ""
            if flag:
                centered(canvas, x, width - 4, _TOP + 122, app.t(flag), label)
            else:
                centered(canvas, x, width - 4, _TOP + 122, str(track["volume"]), small)
        canvas.rect(_LEFT, _BOTTOM - 29, _WIDTH, 1)
        name = f"{app.selected_track + 1}  {app.instrument_name(app.selected_track)}"
        canvas.text(_LEFT, _BOTTOM - 10, strong.fit(name, 200), strong)
        canvas.text(_RIGHT, _BOTTOM - 10, small.fit(app.t("hint_mix"), 180), small, right=True)


class Steps(Page):
    name, horizontal = "steps", True
    ROWS, CELL, ROW, GUTTER = 8, 20, 17, 66

    def __init__(self, app):
        super().__init__(app)
        self.step = 0
        self._scroll = {}

    def _rows(self):
        """[(key, label)] on screen from top to bottom, around the current lane."""
        app, lane = self.app, self.app.current_lane()
        kit = app.track_lanes(app.selected_track)
        if kit:
            position = next((n for n, (key, _) in enumerate(kit) if key == lane), 0)
            first = position // self.ROWS * self.ROWS
            return kit[first:first + self.ROWS]
        low = self._scroll.get(app.selected_track, lane - 3)
        low = max(0, min(low, lane), lane - self.ROWS + 1)
        self._scroll[app.selected_track] = low = min(low, 128 - self.ROWS)
        return [(key, key_name(key)) for key in range(low + self.ROWS - 1, low - 1, -1)]

    def _move_lane(self, direction):
        app = self.app
        kit = app.track_lanes(app.selected_track)
        if not kit:
            app.press("lane", key=app.current_lane() - direction)
            return
        keys = [key for key, _ in kit]
        lane = app.current_lane()
        position = keys.index(lane) if lane in keys else 0
        app.press("lane", key=keys[max(0, min(len(keys) - 1, position + direction))])

    def key(self, name):
        app = self.app
        if name in ("left", "right"):
            bars = app.project["patterns"][app.engine.pattern]["bars"]
            place = (app.bar * 16 + self.step + (1 if name == "right" else -1)) % (bars * 16)
            self.step = place % 16
            app.press("bar", bar=place // 16)
        elif name in ("up", "down"):
            self._move_lane(1 if name == "down" else -1)
        elif name == "a":
            app.press("toggle_step", step=app.bar * 16 + self.step)
        else:
            return False
        return True

    def draw(self, canvas, focused):
        app, rows, lane = self.app, self._rows(), self.app.current_lane()
        grid = _LEFT + self.GUTTER
        steps = {}
        for tick, key, velocity, length in app.pattern_notes():
            step = (tick + STEP // 2) // STEP - app.bar * 16
            steps.setdefault(key, []).append((step, velocity, max(1, round(length / STEP))))
        kit = is_kit(app.project["tracks"][app.selected_track]["instrument"])
        for row, (key, text) in enumerate(rows):
            y = _TOP + row * self.ROW
            if key == lane:
                canvas.rect(_LEFT, y, self.GUTTER - 4, self.ROW - 1)
            canvas.text(_LEFT + 3, y + 12, small.fit(text, self.GUTTER - 9), small, key != lane)
            for step in range(16):
                x = grid + step * self.CELL
                if not kit and key % 12 in _ACCIDENTALS:
                    dither(canvas, x + 1, y + 1, self.CELL - 2, self.ROW - 3, 5)
                canvas.rect(x + self.CELL // 2 - 1, y + self.ROW // 2 - 1, 2, 2)
            for step, velocity, length in steps.get(key, ()):
                first, last = max(0, step), min(16, step + (1 if kit else length))
                if first < last:
                    x, width = grid + first * self.CELL + 2, (last - first) * self.CELL - 4
                    canvas.rect(x, y + 2, width, self.ROW - 5, False)
                    if velocity > 70:
                        canvas.rect(x, y + 2, width, self.ROW - 5)
                    else:
                        dither(canvas, x, y + 2, width, self.ROW - 5)
                        canvas.frame(x, y + 2, width, self.ROW - 5)
            if key == lane and focused:
                x = grid + self.step * self.CELL
                canvas.frame(x, y, self.CELL, self.ROW - 1)
                canvas.frame(x - 1, y - 1, self.CELL + 2, self.ROW + 1)
        height = self.ROWS * self.ROW
        for beat in range(5):
            canvas.rect(grid + beat * 4 * self.CELL, _TOP, 1, height)
        segment, tick = app.engine.position()
        if segment and segment.pattern == app.engine.pattern and tick // BAR == app.bar:
            x = grid + int(tick % BAR * self.CELL / STEP)
            canvas.rect(x - 1, _TOP - 3, 3, 3)
            canvas.rect(x, _TOP, 1, height)
        bars = app.project["patterns"][app.engine.pattern]["bars"]
        y = _BOTTOM - 9
        name = f"{app.selected_track + 1}  {app.instrument_name(app.selected_track)}"
        canvas.text(_LEFT, y, strong.fit(name, 190), strong)
        for bar in range(bars):
            x = _RIGHT - (bars - bar) * 14
            canvas.frame(x, y - 10, 11, 11)
            if bar == app.bar:
                canvas.rect(x + 2, y - 8, 7, 7)
        canvas.text(_RIGHT - bars * 14 - 6, y, app.t("bar"), small, right=True)


class Tone(Page):
    name, horizontal = "tone", True

    def __init__(self, app):
        super().__init__(app)
        self.cursor = 0

    def key(self, name):
        if name in ("left", "right"):
            self.cursor = (self.cursor + (1 if name == "right" else -1)) % len(PARAMS)
        elif name in ("up", "down"):
            param = PARAMS[self.cursor]
            value = self.app.project["tracks"][self.app.selected_track][param]
            self.app.press("param", param=param, value=value + (4 if name == "up" else -4))
        elif name == "a":
            self.cursor = (self.cursor + 4) % len(PARAMS)
        else:
            return False
        return True

    def draw(self, canvas, focused):
        app = self.app
        track, width = app.project["tracks"][app.selected_track], _WIDTH // 4
        for n, param in enumerate(PARAMS):
            x, y, value = _LEFT + n % 4 * width, _TOP + n // 4 * 70, track[param]
            chosen = focused and n == self.cursor
            if chosen:
                canvas.rect(x, y, width - 6, 16)
            centered(canvas, x, width - 6, y + 12, app.t(f"param_{param}"), label, not chosen)
            centered(canvas, x, width - 6, y + 38, self.text(param, value), number)
            bar, middle = width - 14, param in ("pan", "cutoff", "release")
            canvas.frame(x + 4, y + 46, bar, 10)
            place = x + 6 + (bar - 5) * value // 127
            start = x + 4 + bar // 2 if middle else x + 5
            canvas.rect(min(start, place), y + 48, abs(place - start) + 1, 6)
            if middle:
                canvas.rect(x + 4 + bar // 2, y + 44, 1, 14)
        canvas.rect(_LEFT, _BOTTOM - 25, _WIDTH, 1)
        name = f"{app.selected_track + 1}  {app.instrument_name(app.selected_track)}"
        canvas.text(_LEFT, _BOTTOM - 8, strong.fit(name, 180), strong)
        canvas.text(_RIGHT, _BOTTOM - 8, small.fit(app.t("hint_tone"), 200), small, right=True)

    @staticmethod
    def text(param, value):
        if param == "pan":
            return "C" if value == 64 else f"L{64 - value}" if value < 64 else f"R{value - 64}"
        if param in ("cutoff", "release"):
            return f"{value - 64:+d}" if value != 64 else "0"
        return str(value)


class List(Page):
    """Rows with a cursor that stays in view."""

    ROW = 18

    def __init__(self, app):
        super().__init__(app)
        self.cursor = self.top = 0

    def rows(self, canvas, x, y, width, count, items, cursor, active, top):
        """Draw [(left text, right text)] and return the first row shown."""
        top = max(0, min(top, cursor), cursor - count + 1)
        top = max(0, min(top, len(items) - count))
        for n, (left, right) in enumerate(items[top:top + count]):
            line, chosen = y + n * self.ROW, top + n == cursor
            if chosen and active:
                canvas.rect(x, line, width, self.ROW - 1)
            elif chosen:
                canvas.frame(x, line, width, self.ROW - 1)
            ink = not (chosen and active)
            used = small.width(right) + 12 if right else 6
            canvas.text(x + 5, line + 13, body.fit(left, width - used - 8), body, ink)
            if right:
                canvas.text(x + width - 6, line + 13, right, small, ink, right=True)
        if len(items) > count:
            length = count * self.ROW
            canvas.rect(x + width + 2, y + length * top // len(items), 2,
                        max(6, length * count // len(items)))
        return top


class Sound(List):
    name = "sound"

    def __init__(self, app):
        super().__init__(app)
        self.families = list(FAMILIES)
        self.family, self.inside, self.family_top = 0, False, 0
        self._for = None

    def _follow(self):
        """Show the instrument of the selected track, unless the user is browsing."""
        app = self.app
        current = (app.selected_track, app.project["tracks"][app.selected_track]["instrument"])
        if current != self._for:
            self._for = current
            family, self.cursor = app.catalog.find(current[1])
            self.family = self.families.index(family)

    def _items(self):
        return self.app.catalog.families[self.families[self.family]]

    def key(self, name):
        self._follow()
        if name in ("up", "down"):
            move = 1 if name == "down" else -1
            if self.inside:
                items = self._items()
                if items:
                    self.cursor = max(0, min(len(items) - 1, self.cursor + move))
                    self._choose()
            else:
                self.family = (self.family + move) % len(self.families)
                self.cursor = 0
        elif name in ("right", "a") and not self.inside:
            if self._items():
                self.inside = True
                self._choose()
        elif name in ("left", "a", "b") and self.inside:
            self.inside = False
        elif name != "right":
            return False
        return True

    def _choose(self):
        identifier = self._items()[self.cursor]["id"]
        self.app.press("instrument", instrument=identifier)
        self._for = (self.app.selected_track, identifier)

    def draw(self, canvas, focused):
        self._follow()
        app, count = self.app, 8
        families = [(app.t(f"family_{f}"), "") for f in self.families]
        self.family_top = self.rows(canvas, _LEFT, _TOP, 118, count, families, self.family,
                                    focused and not self.inside, self.family_top)
        items = [(i["name"], {"ms": "A", "gu": "B"}.get(i["id"][:2], "")) for i in self._items()]
        self.cursor = min(self.cursor, max(0, len(items) - 1))
        if items:
            self.top = self.rows(canvas, _LEFT + 132, _TOP, _WIDTH - 138, count, items,
                                 self.cursor, focused and self.inside, self.top)
        else:
            canvas.text(_LEFT + 140, _TOP + 30, body.fit(app.t("no_samples"), 240), body)
        canvas.text(_LEFT, _BOTTOM - 6, small.fit(
            f"{app.t('track')} {app.selected_track + 1}  -  {app.t('hint_sound')}", _WIDTH), small)


class Song(Page):
    name, horizontal = "song", True

    def __init__(self, app):
        super().__init__(app)
        self.chain = False  # whether the cursor is on the chain or on the patterns
        self.cursor = 0

    def key(self, name):
        app, song = self.app, self.app.project["song"]
        if name in ("left", "right"):
            move = 1 if name == "right" else -1
            if self.chain:
                self.cursor = max(0, min(len(song), self.cursor + move))
            else:
                app.press("next_pattern" if move > 0 else "previous_pattern")
        elif name == "down":
            self.chain = True
        elif name == "up":
            if not self.chain:
                return False
            self.chain = False
        elif name == "a":
            if not self.chain:
                app.press("song_append")
            elif self.cursor >= len(song):
                app.press("toggle_mode")
            else:
                app.press("song_cycle", index=self.cursor)
        else:
            return False
        return True

    def draw(self, canvas, focused):
        app = self.app
        project, width = app.project, _WIDTH // 8
        segment, _ = app.engine.position()
        for n in range(PATTERNS):
            x, y = _LEFT + n % 8 * width, _TOP + n // 8 * 28
            chosen, used = n == app.engine.pattern, any(project["patterns"][n]["notes"])
            canvas.frame(x, y, width - 4, 24)
            if chosen:
                canvas.rect(x + 2, y + 2, width - 8, 20)
            if focused and not self.chain and chosen:
                canvas.frame(x - 2, y - 2, width, 28)
            centered(canvas, x, width - 4, y + 17, str(n + 1), strong if used else small,
                     not chosen)
            if used:
                canvas.rect(x + 4, y + 4, 4, 4, not chosen)
            if segment and segment.pattern == n:
                canvas.rect(x + width - 12, y + 4, 4, 4, not chosen)
        y = _TOP + 64
        canvas.rect(_LEFT, y, _WIDTH, 1)
        mode = app.t("mode_song" if app.engine.song_mode else "mode_pattern")
        canvas.text(_LEFT, y + 16, mode, strong)
        canvas.text(_RIGHT, y + 16, small.fit(app.t(
            "hint_chain" if self.chain else "hint_patterns"), 260), small, right=True)
        entries = [(str(p + 1), f"x{r}") for p, r in project["song"]] + [(">", "")]
        self.cursor = min(self.cursor, len(entries) - 1)
        first = max(0, self.cursor // 9 - 1) * 9
        playing = segment.entry[0] if segment and segment.entry else None
        for n, (pattern, repeats) in enumerate(entries[first:first + 18]):
            index, x, line = first + n, _LEFT + n % 9 * 43, y + 24 + n // 9 * 34
            canvas.frame(x, line, 39, 30)
            if index == playing:
                canvas.rect(x + 2, line + 2, 35, 26)
            if repeats:
                canvas.text(x + 5, line + 20, pattern, strong, index != playing)
                canvas.text(x + 35, line + 20, repeats, small, index != playing, right=True)
            else:
                centered(canvas, x, 39, line + 20, app.t("mode_short"), label)
            if focused and self.chain and index == self.cursor:
                canvas.frame(x - 2, line - 2, 43, 34)
                canvas.frame(x - 1, line - 1, 41, 32)


class Files(List):
    name = "files"

    def __init__(self, app):
        super().__init__(app)
        self.opening = None  # the projects on offer, while choosing one

    def _menu(self):
        app, recorder = self.app, self.app.recorder
        tape = recorder.active and recorder.source != "sample"
        sampling = recorder.active and recorder.source == "sample"
        clock = f"{int(recorder.seconds) // 60}:{int(recorder.seconds) % 60:02d}"
        working = any(job["status"] == "working" for job in app.jobs)
        items = [("save", "save", {}, "*" if app.dirty else ""), ("open", None, {}, ">")]
        if tape:
            items.append(("tape_stop", "tape_stop", {}, clock))
        else:
            items += [("tape_mix", "tape_start", {"source": "mix"}, ""),
                      ("tape_mix_mic", "tape_start", {"source": "mix_mic"}, "")]
        items.append(("sample_stop", "sample_stop", {}, clock) if sampling else
                     ("sample_start", "sample_start", {}, ""))
        items += [(f"export_{kind}", "export", {"kind": kind}, "..." if working else "")
                  for kind in ("wav", "mp3", "flac", "mid", "stems")]
        return items + [("save_copy", "save_copy", {}, ""), ("new", "new", {}, ""),
                        ("demo", "demo", {}, "")]

    def key(self, name):
        from . import paths

        items = self.opening if self.opening is not None else self._menu()
        self.cursor = min(self.cursor, max(0, len(items) - 1))
        if name in ("up", "down"):
            if items:
                self.cursor = (self.cursor + (1 if name == "down" else -1)) % len(items)
        elif self.opening is not None:
            if name == "a" and items:
                self.app.press("load", name=items[self.cursor])
            elif name not in ("a", "b", "left"):
                return True
            self.opening, self.cursor = None, 1
        elif name == "a":
            _, command, arguments, _ = items[self.cursor]
            if command:
                self.app.press(command, **arguments)
            else:
                self.opening = [f["name"] for f in paths.listing("projects")]
                self.cursor = 0
        else:
            return False
        return True

    def draw(self, canvas, focused):
        app = self.app
        if self.opening is None:
            items = [(app.t(f"menu_{key}"), note) for key, _, _, note in self._menu()]
            title = app.project["name"] + (" *" if app.dirty else "")
        else:
            items = [(name[:-5], "") for name in self.opening]
            title = app.t("menu_open")
        canvas.text(_LEFT, _TOP + 12, strong.fit(title, _WIDTH), strong)
        self.cursor = min(self.cursor, max(0, len(items) - 1))
        if items:
            self.top = self.rows(canvas, _LEFT, _TOP + 20, _WIDTH - 8, 8, items, self.cursor,
                                 focused, self.top)
        else:
            canvas.text(_LEFT + 5, _TOP + 40, app.t("no_projects"), body)


class Setup(List):
    name = "setup"

    def __init__(self, app):
        super().__init__(app)
        self.editing = False

    def _rows(self):
        """[(key, value, function that moves it by n)]"""
        app, project, engine = self.app, self.app.project, self.app.engine
        on = {True: app.t("on"), False: app.t("off")}

        def cycle(names, current, command, argument):
            return lambda n: app.press(command, **{
                argument: names[(names.index(current) + n) % len(names)]})

        bars, grids = project["patterns"][engine.pattern]["bars"], list(QUANTIZE)
        codes = [code for code, _ in i18n.languages()]
        rows = [
            ("tempo", f"{project['bpm']:g}", lambda n: app.press("bpm", value=project["bpm"] + n)),
            ("swing", f"{project['swing']}%",
             lambda n: app.press("swing", value=project["swing"] + n)),
            ("bars", str(bars), lambda n: app.press("bars", bars=max(1, min(MAX_BARS, bars + n)))),
            ("master", str(project["master"]),
             lambda n: app.press("master", value=project["master"] + 2 * n)),
            ("quantize", on[False] if app.quantize == "off" else app.quantize,
             cycle(grids, app.quantize, "quantize", "name")),
            ("metronome", on[engine.metronome], lambda n: app.press("toggle_metronome")),
            ("count_in", on[engine.count_in], lambda n: app.press("toggle_count_in")),
            ("overdub", on[engine.overdub], lambda n: app.press("toggle_overdub")),
            ("pads", app.t(f"pad_mode_{app.pad_mode}"),
             cycle(PAD_MODES, app.pad_mode, "pad_mode", "mode")),
            ("language", app.t("language_name"),
             cycle(codes, app.language, "language", "code")),
            ("updates", app.update_text, lambda n: None),
        ]
        return rows

    def key(self, name):
        rows = self._rows()
        if name in ("up", "down"):
            if self.editing:
                rows[self.cursor][2](1 if name == "up" else -1)
            else:
                self.cursor = (self.cursor + (1 if name == "down" else -1)) % len(rows)
        elif name in ("left", "right"):
            rows[self.cursor][2](1 if name == "right" else -1)
        elif name == "a" and rows[self.cursor][0] == "updates":
            self.app.press("update")
        elif name == "a":
            self.editing = not self.editing
        elif name == "b" and self.editing:
            self.editing = False
        else:
            return False
        return True

    def draw(self, canvas, focused):
        app = self.app
        items = [(app.t(f"set_{key}"), f"< {value} >" if self.editing and n == self.cursor
                  else value) for n, (key, value, _) in enumerate(self._rows())]
        self.top = self.rows(canvas, _LEFT, _TOP, 214, 9, items, self.cursor, focused, self.top)
        x = _LEFT + 230
        canvas.rect(x - 7, _TOP, 1, _BOTTOM - _TOP)
        canvas.text(x, _TOP + 12, app.t("web_panel"), label)
        if app.web_port:
            address = app.web_address()
            canvas.text(x, _TOP + 28, small.fit(address, _RIGHT - x), small)
            canvas.text(x, _TOP + 44, app.t("web_pin"), small)
            canvas.text(x, _TOP + 64, f"{app.pin[:3]} {app.pin[3:]}", number)
        else:
            canvas.text(x, _TOP + 28, app.t("off"), small)
        canvas.text(x, _TOP + 94, app.t("controller"), label)
        devices = app.controller.midi.devices if app.controller.midi else []
        canvas.text(x, _TOP + 110, small.fit(
            ", ".join(devices) or app.t("no_controller"), _RIGHT - x), small)
        canvas.text(x, _TOP + 140, app.t("version"), label)
        canvas.text(x, _TOP + 156, __version__, small)


class Screen:
    def __init__(self, app):
        self.app = app
        self.pages = [page(app) for page in (Mix, Steps, Tone, Sound, Song, Files, Setup)]
        self.current, self.inside = 0, False
        self._button_at = 0.0
        self._input_at = time.monotonic()
        self.asked_at = None  # when the question about an update appeared

    def ask(self):
        """Decide whether to show the question: never while the user is busy."""
        now = time.monotonic()
        if not self.app.updater.prompt or self.app.busy:
            self.asked_at = None
        elif self.asked_at is None and now - self._input_at > _ASK_AFTER:
            self.asked_at = now
        return self.asked_at is not None

    def _answer(self, name):
        if time.monotonic() - self.asked_at < _ASK_GUARD:
            return
        if name == "a":
            self.app.press("update")
        elif name in ("b", "button"):
            self.app.updater.prompt = False
            self.asked_at = None

    @property
    def page(self):
        return self.pages[self.current]

    @property
    def handles_back(self):
        """B leaves the page; on the tabs it belongs to the system's app switcher."""
        return self.inside or self.asked_at is not None

    def go(self, index):
        self.current = index % len(self.pages)
        self.app.page = self.page.name
        self.app.touch()

    def input(self, name):
        now = self._input_at = time.monotonic()
        if self.asked_at is not None:
            if name == "button":
                self._button_at = now
            self._answer(name)
        elif name == "button":
            self._button_at = now
            self.app.press("toggle_play")
        elif name in ("up", "down", "left", "right") \
                and now - self._button_at < _SWIPE_AFTER_BUTTON:
            return  # the click also registered as a swipe
        elif self.inside:
            if not self.page.key(name) and name in ("b", "up"):
                self.inside = False
        elif name in ("left", "right"):
            self.go(self.current + (1 if name == "right" else -1))
        elif name in ("down", "a"):
            self.inside = True

    def controller(self):
        """Apply what the controller's encoder did."""
        events = self.app.ui_events
        while events:
            kind, steps = events.popleft()
            self._input_at = time.monotonic()
            if self.asked_at is not None:
                self._answer("a" if kind == "push" else kind)
            elif kind == "page":
                self.go(self.current + (1 if steps > 0 else -1))
                self.inside = True
            elif kind == "push":
                self.inside = True
                self.page.key("a")
            else:
                self.inside = True
                horizontal = self.page.horizontal
                name = ("right" if steps > 0 else "left") if horizontal else \
                    ("down" if steps > 0 else "up")
                if getattr(self.page, "editing", False):
                    name = "right" if steps > 0 else "left"
                for _ in range(min(8, abs(steps))):
                    self.page.key(name)

    def draw(self):
        canvas = Canvas()
        with self.app.lock:
            self._header(canvas)
            self._tabs(canvas)
            self.page.draw(canvas, self.inside)
            self._notice(canvas)
            if self.asked_at is not None:
                self._question(canvas)
        return canvas.to_wire()

    def _header(self, canvas):
        app, engine = self.app, self.app.engine
        segment, tick = engine.position()
        canvas.rect(4, 4, 392, 19)
        if engine.recording:
            for row, inset in enumerate((3, 1, 1, 0, 0, 0, 0, 1, 1, 3)):
                canvas.rect(10 + inset, 8 + row, 10 - 2 * inset, 1, False)
        elif engine.playing:
            for row in range(11):
                canvas.rect(11, 8 + row, 2 * min(row, 10 - row) + 1, 1, False)
        else:
            canvas.rect(11, 9, 9, 9, False)
        if engine.playing and segment is None:
            place = f"-{int(-tick // 96) + 1}"
        else:
            place = f"{int(tick // BAR) + 1}.{int(tick % BAR // 96) + 1}"
        playing = segment.pattern if segment else engine.pattern
        x = canvas.text(28, 18, f"P{playing + 1}", strong, False)
        canvas.text(x + 8, 18, place, body, False)
        canvas.text(100, 18, f"{app.project['bpm']:g} BPM", strong, False)
        canvas.text(176, 18, app.t("mode_song" if engine.song_mode else "mode_pattern"), small,
                    False)
        right = 389
        if app.recorder.active:
            canvas.rect(right - 38, 7, 40, 13, False)
            canvas.text(right, 17, app.t("on_air"), label, right=True)
            right -= 46
        text = f"{app.t('pads')}: {app.t('pad_mode_' + app.pad_mode)}"
        canvas.text(right, 18, small.fit(text, right - 250), small, False, right=True)

    def _tabs(self, canvas):
        width = 392 // len(self.pages)
        for n, page in enumerate(self.pages):
            x, chosen = 4 + n * width, n == self.current
            if chosen and not self.inside:
                canvas.rect(x, 26, width, 15)
            centered(canvas, x, width, 38, self.app.t(f"page_{page.name}"),
                     label if chosen else small, not (chosen and not self.inside))
        canvas.rect(4, 41, 392, 1)
        if self.inside:
            canvas.rect(4 + self.current * width, 39, width, 3)

    def _question(self, canvas):
        t, x, y, width = self.app.t, 60, 78, 280
        canvas.rect(x - 4, y - 4, width + 8, 98, False)
        canvas.frame(x, y, width, 90)
        canvas.frame(x + 1, y + 1, width - 2, 88)
        title = t("update_title", version=self.app.updater.version)
        centered(canvas, x + 8, width - 16, y + 24, title, strong)
        centered(canvas, x + 8, width - 16, y + 43, t("update_question"), body)
        for n, (key, text) in enumerate((("A", "update_restart"), ("B", "update_later"))):
            left = x + 12 + n * 130
            canvas.rect(left, y + 56, 126, 24)
            centered(canvas, left, 126, y + 73, f"{key}  {t(text)}", strong, False)

    def _notice(self, canvas):
        text = self.app.notice
        if text:
            text = strong.fit(text, 360)
            width = strong.width(text) + 24
            x = 200 - width // 2
            canvas.rect(x - 3, 181, width + 6, 30, False)
            canvas.rect(x, 184, width, 24)
            canvas.text(x + 12, 201, text, strong, False)


def run(app, window):
    """Draw until the user closes the window or accepts a new version."""
    screen = Screen(app)
    app.wake_screen = window.wake
    shown, confirmed = None, False
    while not app.restart.is_set():
        moving = app.engine.playing or app.recorder.active or app.notice
        inputs = window.wait(0.05 if moving and window.visible else 0.5)
        for name in inputs:
            screen.input(name)
        screen.controller()
        if not window.visible:
            app.visible.clear()
            shown = None
            continue
        app.visible.set()
        screen.ask()
        if window.ready:
            frame = (screen.draw(), screen.handles_back)
            if (inputs or frame != shown) and window.submit(*frame):
                shown = frame
                if not confirmed:
                    updates.confirm()
                    confirmed = True
