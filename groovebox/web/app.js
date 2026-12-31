"use strict";

const PPQ = 96, STEP = PPQ / 4, BAR = PPQ * 4;
const PARAMS = ["volume", "pan", "cutoff", "resonance", "attack", "release", "reverb", "chorus"];
const CENTERED = new Set(["pan", "cutoff", "release"]);
const QUANTIZE = ["off", "1/8", "1/8T", "1/16", "1/16T", "1/32"];
const PAD_MODES = ["play", "steps", "tracks", "patterns"];
const FORMATS = ["wav", "mp3", "flac", "mid", "stems"];
const KEYS = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"];
const LANE = 20, GUTTER = 84, CELL = 24;

const $ = id => document.getElementById(id);
let texts = {}, language = "", state = null, position = null, catalog = null;
let tab = "play", family = null, toastTimer = 0, clockOffset = 0;

const t = key => texts[key] ?? key;

/* Elements are always built this way, so names from files are never read as HTML. */
function el(tag, properties = {}, ...children) {
  const node = Object.assign(document.createElement(tag), properties);
  node.append(...children);
  return node;
}

/* Requests */

async function request(method, url, body, type) {
  const answer = await fetch(url, {method, body, headers: type ? {"Content-Type": type} : {}});
  if (answer.status === 401) { showLogin(); throw new Error("login"); }
  const data = await answer.json();
  if (!answer.ok) throw new Error(data.error);
  return data;
}

async function run(command, args = {}) {
  try {
    await request("POST", "/api/do", JSON.stringify({...args, do: command}), "application/json");
  } catch (error) {
    if (error.message !== "login") toast(error.message);
  }
}

/* Sliders send their latest value at most every 60 ms. */
const waiting = new Map();
function runSoon(command, args, id = command) {
  const known = waiting.has(id);
  waiting.set(id, [command, args]);
  if (!known) setTimeout(() => {
    const [name, latest] = waiting.get(id);
    waiting.delete(id);
    run(name, latest);
  }, 60);
}

function toast(message) {
  $("toast").textContent = message;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { $("toast").textContent = ""; }, 4000);
}

/* Session */

async function loadTexts() {
  const data = await (await fetch("/api/language")).json();
  texts = data.texts;
  language = data.language;
  document.documentElement.lang = language;
  for (const node of document.querySelectorAll("[data-t]")) node.textContent = t(node.dataset.t);
  for (const node of document.querySelectorAll("[data-label]")) {
    node.title = t(node.dataset.label);
    node.setAttribute("aria-label", node.title);
  }
  $("search").placeholder = t("web_search");
  $("search").setAttribute("aria-label", t("web_search"));
  $("family").setAttribute("aria-label", t("page_sound"));
}

let events = null;
function showLogin() {
  events?.close();
  events = null;
  $("panel").hidden = true;
  $("login").hidden = false;
  $("pin").focus();
}

$("login").addEventListener("submit", async event => {
  event.preventDefault();
  const pin = $("pin").value.replace(/\D/g, "");
  const answer = await fetch("/api/login", {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({pin})});
  $("login-error").textContent = answer.ok ? "" : t(answer.status === 429 ? "web_wait" : "web_wrong_pin");
  $("pin").value = "";
  if (answer.ok) start();
});

async function start() {
  try {
    catalog = await request("GET", "/api/catalog");
  } catch { return; }
  $("login").hidden = true;
  $("panel").hidden = false;
  connect();
}

function connect() {
  events?.close();
  events = new EventSource("/api/events");
  events.addEventListener("state", event => { state = JSON.parse(event.data); renderSoon(); });
  events.addEventListener("position", event => {
    position = JSON.parse(event.data);
    clockOffset = performance.now();
    renderPosition();
  });
  events.onerror = () => {
    if (events.readyState !== EventSource.CLOSED) return;  // the browser is retrying
    events = null;
    setTimeout(() => { if (!events && !$("panel").hidden) start(); }, 2000);
  };
}

/* Rendering */

let rendering = false;
function renderSoon() {
  if (rendering) return;
  rendering = true;
  requestAnimationFrame(async () => {
    rendering = false;
    if (state.language !== language) { await loadTexts(); family = null; }
    render();
  });
}

/* A control the user is holding keeps its value. */
function setValue(node, value) {
  if (document.activeElement !== node || node.type === "range" && !node.matches(":active"))
    node.value = value;
}

function options(node, items, chosen) {
  const wanted = JSON.stringify(items);
  if (node.dataset.items !== wanted) {
    node.dataset.items = wanted;
    node.replaceChildren(...items.map(([value, textContent]) => el("option", {value, textContent})));
  }
  setValue(node, chosen);
}

function render() {
  const {project} = state;
  document.title = `${project.name} - Lapis Groovebox`;
  $("name").textContent = project.name + (state.dirty ? " *" : "");
  setValue($("bpm"), project.bpm);
  setValue($("swing"), project.swing);
  setValue($("master"), project.master);
  options($("quantize"), QUANTIZE.map(q => [q, q === "off" ? t("off") : q]), state.quantize);
  for (const id of ["metronome", "overdub", "count_in"]) setOn($(id), state[id]);
  setOn($("mode"), state.song_mode);
  $("mode").textContent = t("mode_song");
  setOn($("loop-song"), state.loop_song);
  $("undo").disabled = !state.undo;
  $("redo").disabled = !state.redo;
  for (const node of document.querySelectorAll("#tabs button")) setOn(node, node.dataset.tab === tab);
  for (const node of document.querySelectorAll("main")) node.hidden = node.dataset.page !== tab;
  if (tab === "play") { renderTracks(); renderPatterns(); renderSound(); renderGrid(); }
  if (tab === "song") renderSong();
  if (tab === "files") renderFileActions();
  if (tab === "setup") renderSetup();
}

function setOn(node, on) {
  node.classList.toggle("on", Boolean(on));
  node.setAttribute("aria-pressed", String(Boolean(on)));
}

function renderTracks() {
  const box = $("tracks");
  if (!box.children.length) {
    for (let n = 0; n < 8; n++) {
      const name = el("button", {className: "name"});
      const mute = el("button", {className: "flag mute", textContent: "M", title: "Mute"});
      const solo = el("button", {className: "flag solo", textContent: "S", title: "Solo"});
      const volume = el("input", {type: "range", min: 0, max: 127});
      const row = el("div", {className: "track"},
        el("div", {className: "meter"}, String(n + 1), el("i")), name, mute, solo, volume);
      row.addEventListener("click", () => run("select_track", {track: n}));
      mute.addEventListener("click", event => { event.stopPropagation(); run("mute", {track: n}); });
      solo.addEventListener("click", event => { event.stopPropagation(); run("solo", {track: n}); });
      volume.addEventListener("click", event => event.stopPropagation());
      volume.addEventListener("input", () =>
        runSoon("param", {param: "volume", track: n, value: +volume.value}, `volume${n}`));
      box.append(row);
    }
  }
  state.project.tracks.forEach((track, n) => {
    const row = box.children[n];
    row.classList.toggle("chosen", n === state.track);
    row.querySelector(".name").textContent = state.names[n];
    row.querySelector(".name").title = state.names[n];
    setOn(row.querySelector(".mute"), track.mute);
    setOn(row.querySelector(".solo"), track.solo);
    const volume = row.querySelector("input");
    volume.setAttribute("aria-label", `${t("param_volume")} ${n + 1}`);
    setValue(volume, track.volume);
  });
}

function patternButtons(box, action) {
  if (!box.children.length)
    for (let n = 0; n < 16; n++) {
      const button = el("button", {textContent: n + 1});
      button.addEventListener("click", () => action(n));
      box.append(button);
    }
  state.project.patterns.forEach((pattern, n) =>
    box.children[n].classList.toggle("used", pattern.notes.some(notes => notes.length)));
}

function renderPatterns() {
  patternButtons($("patterns"), n => run("pattern", {pattern: n}));
  [...$("patterns").children].forEach((node, n) => setOn(node, n === state.pattern));
  setValue($("bars"), state.project.patterns[state.pattern].bars);
}

function shown(param, value) {
  if (param === "pan") return value === 64 ? "C" : value < 64 ? `L${64 - value}` : `R${value - 64}`;
  if (CENTERED.has(param)) return value > 64 ? `+${value - 64}` : String(value - 64);
  return String(value);
}

function renderSound() {
  const track = state.project.tracks[state.track];
  $("sound-title").textContent = `${state.track + 1}. ${state.names[state.track]}`;
  const box = $("knobs");
  if (!box.children.length)
    for (const param of PARAMS) {
      const input = el("input", {type: "range", min: 0, max: 127});
      const output = el("output");
      input.addEventListener("input", () => {
        output.textContent = shown(param, +input.value);
        runSoon("param", {param, value: +input.value}, param);
      });
      if (CENTERED.has(param)) input.addEventListener("dblclick", () => run("param", {param, value: 64}));
      box.append(el("label", {}, el("span"), output, input));
    }
  PARAMS.forEach((param, n) => {
    const node = box.children[n];
    node.querySelector("span").textContent = t(`param_${param}`);
    node.querySelector("output").textContent = shown(param, track[param]);
    setValue(node.querySelector("input"), track[param]);
  });
  const current = Object.keys(catalog.families)
    .find(f => catalog.families[f].some(i => i.id === track.instrument));
  if (!family || renderSound.of !== `${state.track} ${track.instrument}`) {
    family = current ?? "drums";
    renderSound.of = `${state.track} ${track.instrument}`;
  }
  options($("family"), Object.keys(catalog.families).map(f => [f, t(`family_${f}`)]), family);
  $("family").value = family;
  renderInstruments();
}

function renderInstruments() {
  const chosen = state.project.tracks[state.track].instrument;
  const wanted = $("search").value.trim().toLowerCase();
  const items = wanted
    ? Object.values(catalog.families).flat().filter(i => i.name.toLowerCase().includes(wanted))
    : catalog.families[family];
  const key = JSON.stringify([wanted, family, items.length, language]);
  const box = $("instruments");
  if (box.dataset.key !== key) {
    box.dataset.key = key;
    box.replaceChildren(...items.map(item => {
      const button = el("button", {}, el("span", {textContent: item.name}),
        el("small", {textContent: {ms: "A", gu: "B"}[item.id.slice(0, 2)] ?? ""}));
      button.dataset.id = item.id;
      button.addEventListener("click", async () => {
        await run("instrument", {instrument: item.id});
        run("preview", {key: item.id.includes(":128:") || item.id.startsWith("slices") ? 38 : 60});
      });
      return button;
    }));
    if (!items.length) box.append(t(wanted ? "web_nothing" : "no_samples"));
  }
  for (const button of box.children) if (button.dataset) setOn(button, button.dataset.id === chosen);
}

/* The note grid: a drum machine for kits and a piano roll for everything else */

const canvas = $("grid"), pen = canvas.getContext("2d");
let drag = null, scrolledFor = "";

function lanes() {
  const kit = state.lanes[state.track];
  if (kit) return kit;
  const rows = [];
  for (let key = 96; key >= 24; key--) rows.push([key, KEYS[key % 12] + (Math.floor(key / 12) - 1)]);
  return rows;
}

function renderGrid() {
  const rows = lanes(), pattern = state.project.patterns[state.pattern];
  const steps = pattern.bars * 16, kit = Boolean(state.lanes[state.track]);
  const cell = Math.max(CELL, Math.floor(($("roll").clientWidth - GUTTER) / steps));
  const width = GUTTER + steps * cell, height = rows.length * LANE, ratio = devicePixelRatio || 1;
  canvas.cell = cell;
  if (canvas.width !== Math.round(width * ratio) || canvas.height !== Math.round(height * ratio)) {
    canvas.width = Math.round(width * ratio);
    canvas.height = Math.round(height * ratio);
    canvas.style.width = `${width}px`;
    canvas.style.height = `${height}px`;
  }
  const css = getComputedStyle(document.documentElement);
  const color = name => css.getPropertyValue(`--${name}`).trim();
  pen.setTransform(ratio, 0, 0, ratio, 0, 0);
  pen.fillStyle = color("card");
  pen.fillRect(0, 0, width, height);
  pen.font = "12px sans-serif";
  pen.textBaseline = "middle";
  const place = new Map();
  rows.forEach(([key, name], n) => {
    place.set(key, n);
    if (!kit && [1, 3, 6, 8, 10].includes(key % 12)) {
      pen.fillStyle = color("key");
      pen.fillRect(GUTTER, n * LANE, width, LANE);
    }
    pen.fillStyle = color("line");
    pen.fillRect(0, (n + 1) * LANE - 1, width, kit || key % 12 === 0 ? 1 : .5);
    if (key === state.lane) {
      pen.fillStyle = color("tint");
      pen.fillRect(0, n * LANE, GUTTER, LANE - 1);
    }
    pen.fillStyle = color(kit || key % 12 === 0 ? "ink" : "soft");
    pen.fillText(name, 8, n * LANE + LANE / 2, GUTTER - 12);
  });
  for (let step = 0; step <= steps; step++) {
    pen.fillStyle = color(step % 16 === 0 ? "soft" : "line");
    pen.fillRect(GUTTER + step * cell, 0, step % 4 === 0 ? 1 : .5, height);
  }
  for (const note of pattern.notes[state.track]) {
    if (!place.has(note[1]) || note[0] >= pattern.bars * BAR) continue;
    const length = drag?.note === note ? drag.length : note[3];
    const x = GUTTER + note[0] / STEP * cell, y = place.get(note[1]) * LANE;
    const w = kit ? cell - 4 : Math.max(5, length / STEP * cell - 2);
    pen.globalAlpha = .35 + .65 * note[2] / 127;
    pen.fillStyle = color("stone");
    pen.beginPath();
    pen.roundRect(x + 1.5, y + 2, Math.min(w, width - x - 2), LANE - 5, 3);
    pen.fill();
    pen.globalAlpha = 1;
  }
  if (position?.playing && position.pattern === state.pattern) {
    pen.fillStyle = color("gold");
    pen.fillRect(GUTTER + playTick() / STEP * cell, 0, 2, height);
  }
  const view = `${state.track} ${kit}`;
  if (scrolledFor !== view) {
    scrolledFor = view;
    const keys = pattern.notes[state.track].map(n => n[1]);
    const middle = keys.length ? keys.reduce((a, b) => a + b) / keys.length : 60;
    $("roll").scrollTop = kit ? 0 : (96 - middle) * LANE - 200;
  }
}

/* Between events the position is estimated, so that the playhead moves smoothly. */
function playTick() {
  const elapsed = Math.min(400, performance.now() - clockOffset) / 1000;
  const length = state.project.patterns[state.pattern].bars * BAR;
  return Math.min(length, position.tick + elapsed * state.project.bpm / 60 * PPQ);
}

function locate(event) {
  const box = canvas.getBoundingClientRect(), rows = lanes();
  const x = event.clientX - box.left - GUTTER, row = Math.floor((event.clientY - box.top) / LANE);
  return {key: rows[Math.max(0, Math.min(rows.length - 1, row))][0], tick: x / canvas.cell * STEP, x};
}

canvas.addEventListener("pointerdown", event => {
  if (event.button) return;
  const at = locate(event), kit = Boolean(state.lanes[state.track]);
  if (at.x < 0) {
    run("lane", {key: at.key});
    run("preview", {key: at.key, velocity: +$("velocity").value});
    return;
  }
  const notes = state.project.patterns[state.pattern].notes[state.track];
  const hit = notes.findLast(n => n[1] === at.key && at.tick >= n[0]
    && at.tick < n[0] + (kit ? STEP : Math.max(n[3], STEP / 2)));
  if (hit) {
    drag = {note: hit, from: at.tick, length: hit[3], moved: false, kit};
  } else {
    const grid = QUANTIZE.includes(state.quantize) && state.quantize === "1/32" ? STEP / 2 : STEP;
    const note = [Math.floor(at.tick / grid) * grid, at.key, +$("velocity").value, grid];
    notes.push(note);
    drag = {note, from: note[0] + grid, length: grid, moved: false, kit, fresh: true};
    run("preview", {key: at.key, velocity: note[2]});
  }
  canvas.setPointerCapture(event.pointerId);
  renderGrid();
});

canvas.addEventListener("pointermove", event => {
  if (!drag || drag.kit) return;
  const change = Math.round((locate(event).tick - drag.from) / (STEP / 2)) * (STEP / 2);
  if (change) drag.moved = true;
  drag.length = Math.max(STEP / 2, drag.note[3] + change);
  renderGrid();
});

canvas.addEventListener("pointerup", () => {
  if (!drag) return;
  const {note, length, moved, fresh} = drag;
  drag = null;
  if (fresh || moved) run("note", {tick: note[0], key: note[1], velocity: note[2], length});
  else run("remove_note", {tick: note[0], key: note[1]});
});
/* A touch that turns into scrolling must not leave a note behind. */
canvas.addEventListener("pointercancel", () => {
  if (drag?.fresh) {
    const notes = state.project.patterns[state.pattern].notes[state.track];
    if (notes.includes(drag.note)) notes.splice(notes.indexOf(drag.note), 1);
  }
  drag = null;
  renderGrid();
});

function renderPosition() {
  if (!state) return;
  setOn($("play"), position.playing);
  $("play").textContent = position.playing ? "■" : "▶";
  setOn($("record"), position.recording);
  const beat = Math.floor(Math.abs(position.tick) / PPQ);
  $("clock").textContent = position.count_in ? `-${beat + 1}`
    : `${Math.floor(position.tick / BAR) + 1}.${beat % 4 + 1}`;
  document.querySelectorAll(".meter i").forEach((node, n) =>
    node.style.setProperty("--level", `${position.levels[n] * 100}%`));
  if (position.notice && position.notice !== renderPosition.notice) toast(position.notice);
  renderPosition.notice = position.notice;
  [...$("patterns").children].forEach((node, n) =>
    node.classList.toggle("sounding", position.playing && n === position.pattern));
  [...$("chain").children].forEach((node, n) =>
    node.classList.toggle("sounding", position.playing && n === position.entry));
  if (tab === "files") renderTape();
}

function animate() {
  if (state && position?.playing && tab === "play" && !$("panel").hidden) renderGrid();
  requestAnimationFrame(animate);
}

/* Song */

function renderSong() {
  const song = state.project.song;
  const change = edit => { const next = song.map(e => [...e]); edit(next); run("song", {entries: next}); };
  $("chain").replaceChildren(...song.map(([pattern, repeats], n) => {
    const times = el("select", {title: t("web_repeats")});
    for (let r = 1; r <= 8; r++) times.append(el("option", {value: r, textContent: `×${r}`}));
    times.value = repeats;
    times.addEventListener("change", () => change(s => { s[n][1] = +times.value; }));
    const button = (textContent, title, edit, disabled = false) => {
      const node = el("button", {textContent, title, disabled});
      node.setAttribute("aria-label", title);
      node.addEventListener("click", () => change(edit));
      return node;
    };
    return el("div", {className: "entry"},
      button("←", t("web_earlier"), s => s.splice(n - 1, 0, ...s.splice(n, 1)), n === 0),
      el("b", {textContent: pattern + 1}), times,
      button("→", t("web_later"), s => s.splice(n + 1, 0, ...s.splice(n, 1)), n === song.length - 1),
      button("×", t("web_remove"), s => s.splice(n, 1)));
  }));
  if (!song.length) $("chain").append(t("song_empty"));
  patternButtons($("add"), n => run("song_append", {pattern: n}));
}

/* Files */

const KIND_TITLES = {recordings: "web_recordings", exports: "web_exports",
  projects: "web_songs", samples: "family_samples"};

function renderFileActions() {
  renderTape();
  const box = $("export"), busy = state.jobs.some(j => j.status === "working");
  box.replaceChildren(...FORMATS.map(kind => {
    const button = el("button", {textContent: t(`web_format_${kind}`), disabled: busy});
    button.addEventListener("click", () => run("export", {kind, whole: $("whole").checked}));
    return button;
  }));
  $("whole").disabled = !state.project.song.length;
  if (!state.project.song.length) $("whole").checked = false;
  $("jobs").replaceChildren(...state.jobs.map(job =>
    el("div", {textContent: `${job.name}: ${t(`web_job_${job.status}`)}`})));
  loadFiles();
}

function renderTape() {
  const source = position?.source ?? null, box = $("tape");
  if (box.dataset.source !== `${source} ${language}`) {
    box.dataset.source = `${source} ${language}`;
    const make = (label, command, args, live) => {
      const node = el("button", {className: live ? "live" : ""}, el("span", {textContent: label}));
      node.addEventListener("click", () => run(command, args));
      return node;
    };
    box.replaceChildren(...(source === "sample" ? [make(t("menu_sample_stop"), "sample_stop", {}, true)]
      : source ? [make(t("menu_tape_stop"), "tape_stop", {}, true)]
        : [make(t("menu_tape_mix"), "tape_start", {source: "mix"}),
          make(t("menu_tape_mix_mic"), "tape_start", {source: "mix_mic"}),
          make(t("web_tape_mic"), "tape_start", {source: "mic"}),
          make(t("menu_sample_start"), "sample_start", {})]));
    if (source) box.append(el("output", {id: "tape-time"}));
  }
  if (source) $("tape-time").textContent = `${Math.floor(position.tape / 60)}:${String(Math.floor(position.tape % 60)).padStart(2, "0")}`;
}

async function loadFiles() {
  let files;
  try { files = await request("GET", "/api/files"); } catch { return; }
  const key = JSON.stringify([files, language]);
  if ($("files").dataset.key === key) return;  // do not interrupt a player
  $("files").dataset.key = key;
  $("files").replaceChildren(...Object.entries(KIND_TITLES).flatMap(([kind, title]) => [
    el("h2", {}, `${t(title)} `, el("span", {textContent: files[kind].length})),
    ...files[kind].map(file => fileRow(kind, file))]));
}

function fileRow(kind, file) {
  const url = `/api/files/${kind}/${encodeURIComponent(file.name)}`;
  const button = (label, action) => {
    const node = el("button", {textContent: t(label)});
    node.addEventListener("click", action);
    return node;
  };
  const again = async (command, args) => { await run(command, args); await refreshCatalog(); loadFiles(); };
  const dot = file.name.lastIndexOf(".");
  const size = file.size > 1e6 ? `${(file.size / 1e6).toFixed(1)} MB` : `${Math.ceil(file.size / 1e3)} kB`;
  const row = el("div", {className: "file"}, el("span", {},
    kind === "exports" ? file.name : file.name.slice(0, dot),
    el("small", {textContent: `${new Date(file.time * 1000).toLocaleString(language)}, ${size}`})));
  if (kind === "projects") row.append(button("web_open", () => run("load", {name: file.name})));
  row.append(el("a", {className: "button", href: url, download: file.name, textContent: t("web_download")}),
    button("web_rename", () => {
      const name = prompt(t("web_new_name"), file.name.slice(0, dot));
      if (name) again("rename", {kind, name: file.name, new: name});
    }),
    button("web_delete", () => {
      if (confirm(`${t("web_delete")}: ${file.name}?`)) again("delete", {kind, name: file.name});
    }));
  if (/\.(wav|mp3|flac)$/.test(file.name))
    row.append(el("audio", {controls: true, preload: "none", src: `${url}?play`}));
  return row;
}

async function refreshCatalog() {
  try {
    catalog = await request("GET", "/api/catalog");
    $("instruments").dataset.key = "";
  } catch { /* the login page is showing */ }
}

function uploader(kind) {
  const input = $(`up-${kind}`);
  input.addEventListener("change", async () => {
    const file = input.files[0];
    input.value = "";
    if (!file) return;
    toast(t("web_uploading"));
    try {
      const {name} = await request("PUT", `/api/upload/${kind}/${encodeURIComponent(file.name)}`, file);
      toast(name);
    } catch (error) { toast(error.message === "size" ? t("web_too_big") : error.message); }
    await refreshCatalog();
    loadFiles();
  });
}

/* Setup */

function renderSetup() {
  const {state: update, text} = state.update;
  $("version").textContent = `${t("version")} ${state.version}.`;
  $("update-state").textContent = update === "idle" ? "" : text;
  $("update").textContent = t(update === "ready" ? "update_restart" : "update_idle");
  $("update").disabled = ["checking", "downloading", "off"].includes(update);
  options($("language"), state.languages, state.language);
  options($("pads"), PAD_MODES.map(m => [m, t(`pad_mode_${m}`)]), state.pad_mode);
  $("devices").textContent = state.devices.join(", ") || t("no_controller");
  $("learn").replaceChildren(...catalog.learnable.map(action => {
    const signatures = Object.keys(state.midi_map).filter(s => state.midi_map[s].action === action);
    const learning = state.learning === action;
    const node = el("button", {textContent: t(learning ? "web_listening" : "web_assign")});
    setOn(node, learning);
    node.addEventListener("click", () => run("learn", {action: learning ? null : action}));
    const row = el("div", {className: "action"},
      el("span", {}, t(`action_${action}`), el("small", {textContent: signatures.join(", ")})), node);
    if (signatures.length) {
      const forget = el("button", {textContent: "×", title: t("web_remove")});
      forget.addEventListener("click", () => signatures.forEach(signature => run("forget", {signature})));
      row.append(forget);
    }
    return row;
  }));
}

/* Controls */

document.addEventListener("click", event => {
  const node = event.target.closest("[data-do]");
  if (node) run(node.dataset.do);
  const wanted = event.target.closest("[data-tab]");
  if (wanted) {
    tab = wanted.dataset.tab;
    $("files").dataset.key = "";
    if (tab === "play") refreshCatalog().then(render);
    render();
  }
});
$("bpm").addEventListener("change", () => run("bpm", {value: +$("bpm").value}));
$("swing").addEventListener("change", () => run("swing", {value: +$("swing").value}));
$("master").addEventListener("input", () => runSoon("master", {value: +$("master").value}));
$("quantize").addEventListener("change", () => run("quantize", {name: $("quantize").value}));
$("bars").addEventListener("change", () => run("bars", {bars: +$("bars").value}));
$("language").addEventListener("change", () => run("language", {code: $("language").value}));
$("pads").addEventListener("change", () => run("pad_mode", {mode: $("pads").value}));
$("family").addEventListener("change", () => {
  family = $("family").value;
  $("search").value = "";
  renderInstruments();
});
$("search").addEventListener("input", renderInstruments);
$("copy").addEventListener("click", () => {
  const target = parseInt(prompt(t("web_copy_to")), 10);
  if (target >= 1 && target <= 16) run("copy_pattern", {target: target - 1});
});
$("save-as").addEventListener("click", () => {
  const name = prompt(t("web_new_name"), state.project.name);
  if (name) run("save", {name});
});
document.addEventListener("keydown", event => {
  if (event.code === "Space" && !event.target.closest("input, select, button, audio, a") && state) {
    event.preventDefault();
    run("toggle_play");
  }
});
addEventListener("resize", () => { if (state) renderSoon(); });
uploader("projects");
uploader("samples");
loadTexts().then(start);
animate();
