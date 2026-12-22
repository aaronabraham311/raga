const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => [...document.querySelectorAll(selector)];
const icons = {
  stage: "M3 10v4m4-9v14m5-17v20m5-16v12m4-9v6",
  sheet: "M3 4h7v6H3zM14 4h7v6h-7zM3 14h7v6H3zM14 14h7v6h-7z",
  studio: "M3 5h18M3 12h18M3 19h18M8 3v4m8 3v4M6 17v4",
  screen: "M3 9V4h5m8 0h5v5M3 15v5h5m8 0h5v-5",
  keys: "M2 5h20v14H2zM6 9h.2m3.7 0h.2m3.7 0h.2m3.7 0h.2M6 12h.2m3.7 0h.2m3.7 0h.2m3.7 0h.2M8 15.3h8",
  left: "M15 6l-6 6 6 6",
  right: "M9 6l6 6-6 6",
  down: "M6 9l6 6 6-6",
  list: "M4 6h.2M4 12h.2M4 18h.2M9 6h11M9 12h11M9 18h11",
  play: "M7 4l13 8-13 8z",
  pause: "M6 5h4v14H6zM14 5h4v14h-4z",
  prev: "M5 5v14M19 5L8 12l11 7z",
  next: "M19 5v14M5 5l11 7-11 7z",
  repeat: "M3 11V9a3 3 0 013-3h14m-4-4 4 4-4 4M21 13v2a3 3 0 01-3 3H4m4 4-4-4 4-4",
  mix: "M5 3v8m0 5v5m7-18v3m0 5v10m7-18v10m0 5v3M2 13h6m1-5h6m1 8h6",
  close: "M5 5l14 14M5 19L19 5",
  check: "M4 12l5 5L20 6",
  arrow: "M3 12h18m-6-6 6 6-6 6",
};
function icon(name) {
  const fill = ["play", "pause", "prev", "next"].includes(name) ? "currentColor" : "none";
  return `<svg width="20" height="20" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.9" fill="${fill}" stroke-linejoin="round" stroke-linecap="round" aria-hidden="true"><path d="${icons[name]}"/></svg>`;
}
$$("[data-icon]").forEach((i) => (i.innerHTML = icon(i.dataset.icon)));

// A family of curves with a shared crossing point, like a vibrating string.
$("#strings").innerHTML = Array.from({ length: 52 }, (_, i) => {
  const t = i / 51;
  return `<path d="M-20 ${14 + 198 * t} C260 ${-18 + 470 * t},350 ${305 - 290 * t},720 173 S1150 ${-95 + 490 * t},1460 ${179 - 157 * t}"/>`;
}).join("");

const audio = $("#audio");
const views = ["stage", "sheet", "studio"];
const menu = $("#menu");
let song,
  score,
  time = 0,
  view = "stage",
  part = "guitar",
  loop = null;
let lastBar,
  lastChange,
  lastTick,
  page,
  frame,
  pendingSeek = null;
const pageSize = () => (innerWidth < 650 ? 1 : innerWidth < 1000 || part === "lead" ? 2 : 4);
const choices =
  typeof practiceData === "undefined" ? [] : library.songs.filter((s) => practiceData[s.id]);
function error(text) {
  $("#error").textContent = text;
  $("#error").hidden = !text;
}

function cover(s) {
  const colors = {
    sakhi: ["#ff734c", "#341954"],
    kizhakku: ["#ffcb42", "#0c504b"],
    flower: ["#201d29", "#ffc96f"],
    pavazha: ["#ffb3ce", "#b12236"],
    radhimaa: ["#b8e7ee", "#28319b"],
  };
  const [bg, ink] = colors[s.id];
  const rings = Array.from(
    { length: 10 },
    (_, i) =>
      `<ellipse cx="32" cy="32" rx="27" ry="${5 + 1.1 * i}" transform="rotate(${i * 13} 32 32)"/>`,
  ).join("");
  return `<svg viewBox="0 0 64 64" aria-hidden="true" style="background:${bg}"><g fill="none" stroke="${ink}" stroke-width="1.5">${rings}</g></svg>`;
}

function loadSong(s, start = null) {
  audio.pause();
  if (loop) setLoop(null);
  song = s;
  score = makeScore(practiceData[s.id]);
  part = "guitar";
  $("#title").textContent = s.title;
  $("#credit").textContent = s.credit;
  document.title = s.title + " · Raga";
  $(".cover").innerHTML = cover(s);
  $("#specs").innerHTML = [s.capo ? "Capo " + s.capo : "No capo", s.key, s.meter, s.bpm + " BPM"]
    .map((v) => `<span>${v}</span>`)
    .join("");
  $("#sections").innerHTML = score.sections
    .map((name, i) => `<option value="${i}">${name} · ${timeLabel(i ? score.starts[i] : 0)}</option>`)
    .join("");
  $("#paper").innerHTML = sheetMarkup(score);
  $("#legend").textContent =
    `Raised numbers mark ${score.size === 7 ? "eighth-note counts" : "beats"}. A dash means rest. Read frets from ${s.capo ? "the capo" : "the nut"}.`;
  $(".count").innerHTML = score.groups.map((n) => `<span>${"<i></i>".repeat(n)}</span>`).join("");
  $("#duration").textContent = timeLabel(score.duration);
  $("#seek").max = score.duration;
  const peaks = score.peaks
    .map((h, i) => `M${4 * i + 2} ${50 - h * 0.46}v${Math.max(3, h * 0.92)}`)
    .join("");
  $("#peaks").innerHTML =
    `<defs><linearGradient id="color"><stop id="played" stop-color="var(--active)"/><stop id="unplayed" stop-color="var(--faint)"/></linearGradient></defs><path stroke="url(#color)" stroke-width="2.6" d="${peaks}"/>`;
  time = start ?? score.events[1]?.time ?? 0;
  changeSource();
  showView(view);
}

function changeSource() {
  const playing = !audio.paused;
  const mix = $("#mix").value;
  const lead = part === "lead";
  $("#mix").options[0].text = lead ? "Song + lead" : "Song + guitar";
  $("#mix").options[2].text = lead ? "Lead only" : "Guitar only";
  $("#mixName").textContent = $("#mix").selectedOptions[0].text;
  const file =
    mix === "song"
      ? "audio/" + song.id
      : song.id + (mix === "guide" ? "-" + part : lead ? "-lead-playalong" : "-playalong");
  error("");
  pendingSeek = time;
  audio.src = "../artifacts/" + file + ".wav";
  audio.defaultPlaybackRate = audio.playbackRate = +$("#rate").value;
  if (playing) startPlaying();
}
audio.onloadedmetadata = () => {
  audio.currentTime = pendingSeek ?? time;
  pendingSeek = null;
  audio.playbackRate = +$("#rate").value;
};
audio.onerror = () =>
  error("This recording is unavailable. Try another mix or song. You can still explore the chart.");

function showView(name) {
  view = name;
  document.body.dataset.view = name;
  for (const v of views) {
    $("#" + v).hidden = v !== name;
    $(`nav [data-view="${v}"]`).setAttribute("aria-pressed", v === name);
  }
  lastBar = lastChange = lastTick = page = null;
  paint();
}
function chordLabel(e, next = false) {
  const name = shapeName(e);
  const cue = next ? "Next " + icon("arrow") : "Play";
  const label = e?.frets ? "Sounds " + e.chord : e?.shape === "-" ? "Let it breathe" : "";
  return `<span class="eyebrow">${cue}</span><strong class="len${name.length}">${name}</strong><span class="sound">${label}</span>`;
}
function stageUpdate(state) {
  const { now, next, count, index } = state;
  if (index !== lastChange) {
    $(".now .shape").innerHTML = chordLabel(now);
    $(".now .neck").innerHTML = diagram(now);
    $(".next .shape").innerHTML = chordLabel(next, true);
    $(".next .neck").innerHTML = diagram(next);
    $(".next").disabled = !next;
  }
  if (count !== lastTick) $$(".count i").forEach((el, i) => el.classList.toggle("lit", count === i));
}

function sheetUpdate({ bar, index, now, next }) {
  if (bar !== lastBar || index !== lastChange) {
    const paper = $("#paper");
    $("#paper .current")?.classList.remove("current");
    $("#paper .hit")?.classList.remove("hit");
    const cell = $(`.cell[data-bar="${bar}"]`);
    if (cell && time < score.end) {
      cell.classList.add("current");
      [...cell.children].findLast((el) => +el.dataset.time <= time + 0.00001)?.classList.add("hit");
      const pos = cell.getBoundingClientRect(),
        box = paper.getBoundingClientRect();
      if (pos.top < box.top + 30 || pos.bottom > box.bottom - 24)
        paper.scrollTop += pos.top - box.top - Math.min(box.height / 3, 110);
    } else if (bar === -1) paper.scrollTop = 0;
    $("#reference").innerHTML = [now, next]
      .map((e, i) => `<div><div>${chordLabel(e, i)}</div>${diagram(e)}</div>`)
      .join("");
  }
}

function studioUpdate({ bar, now, next, index }) {
  const n = pageSize(),
    first = Math.max(0, Math.floor(bar / n) * n);
  if (page !== first) {
    page = first;
    $("#parts").innerHTML = score.tabs.lead
      ? ["guitar", "lead"]
          .map(
            (id) =>
              `<button data-part="${id}" aria-pressed="${part === id}">${id === "lead" ? "Vocal melody" : "Guitar"}</button>`,
          )
          .join("")
      : "Acoustic guitar";
    $("#back").disabled = first === 0;
    $("#forward").disabled = first + n >= score.bars.length;
    $("#pages").textContent =
      n === 1 ? "Bar " + (first + 1) : `Bars ${first + 1}–${Math.min(first + n, score.bars.length)}`;
    $("#tab").innerHTML = tabMarkup(score, part, first, n);
    $("#tabHint").textContent =
      part === "lead" ? "Vocal melody on guitar · 12/8" : "Standard tuning · E A D G B e";
  }
  if (index !== lastChange) $("#tabNow").textContent = shapeName(now) + " → " + shapeName(next);
  const active =
    time < score.end && $$("#tab button").findLast((el) => +el.dataset.time <= time + 0.00001);
  const old = $("#tab .hit");
  if (active !== old) {
    old?.classList.remove("hit");
    if (active) active.classList.add("hit");
  }
}

function paint() {
  if (!score) return;
  const state = score.at(time);
  // Preview the shape the listener will actually return to at a loop boundary.
  if (loop && (!state.next || state.next.time >= loop.end - 0.00001)) {
    state.next = score.at(loop.start).now;
  }
  const { bar, section, count, index } = state;
  if (bar !== lastBar || time >= score.end) {
    $("#sectionName").textContent = score.sections[section];
    $("#sections").value = section;
    $("#bars").textContent =
      bar < 0 ? "Lead-in" : time >= score.end ? "Outro" : `Bar ${bar + 1} / ${score.bars.length}`;
  }
  if (view === "stage") stageUpdate(state);
  if (view === "sheet") sheetUpdate(state);
  if (view === "studio") studioUpdate(state);
  lastBar = bar;
  lastTick = count;
  lastChange = index;
  $("#elapsed").textContent = timeLabel(time);
  $("#seek").value = time;
  $("#seek").setAttribute("aria-valuetext", timeLabel(time) + " " + shapeName(state.now));
  const pct = (100 * time) / score.duration + "%";
  $("#needle").style.left = pct;
  $("#played").setAttribute("offset", pct);
  $("#unplayed").setAttribute("offset", pct);
}

function seek(t) {
  if (loop && (t < loop.start || t >= loop.end)) setLoop(null);
  time = Math.max(0, Math.min(score.duration, t));
  if (audio.readyState) audio.currentTime = time;
  else pendingSeek = time;
  paint();
}
function move(dir) {
  if (loop && dir > 0 && (score.at(time).next?.time ?? Infinity) >= loop.end - 0.00001) {
    seek(loop.start);
    return;
  }
  const { index } = score.at(time);
  seek(score.events[index + dir]?.time ?? (dir < 0 ? 0 : score.duration));
}
function setLoop(kind) {
  loop = null;
  lastChange = null;
  $("#region").hidden = !kind;
  $("#repeat").setAttribute("aria-pressed", !!kind);
  $("#repeat span").textContent = kind ? "Looping " + kind : "Loop change";
  if (!kind) {
    paint();
    return;
  }
  const [start, end] = score.range(time, kind);
  loop = { start, end, kind };
  $("#region").style.left = (100 * start) / score.duration + "%";
  $("#region").style.width = (100 * (end - start)) / score.duration + "%";
  seek(start);
  if (audio.paused) startPlaying();
}
function sync() {
  if (pendingSeek !== null || audio.error || audio.seeking) return;
  time = audio.currentTime;
  if (loop && time >= loop.end) seek(loop.start);
  else paint();
}
function tick() {
  sync();
  if (!audio.paused) frame = requestAnimationFrame(tick);
}
function playState() {
  $("#play").innerHTML = icon(audio.paused ? "play" : "pause");
  $("#play").setAttribute("aria-label", audio.paused ? "Play" : "Pause");
  document.body.classList.toggle("playing", !audio.paused);
  cancelAnimationFrame(frame);
  if (!audio.paused) tick();
  else sync();
}
function startPlaying() {
  if (time >= score.duration - 0.001) seek(0);
  audio.play().catch((e) => {
    if (e.name !== "AbortError") error("Unable to play this track. Choose another mix or song.");
  });
}
audio.onplay = audio.onpause = playState;
audio.onseeked = sync;
audio.ontimeupdate = () => {
  if (document.hidden) sync();
};
audio.onended = () => {
  if (loop) {
    seek(loop.start);
    startPlaying();
  } else playState();
};
$("#play").onclick = () => (audio.paused ? startPlaying() : audio.pause());
$("#prev").onclick = () => move(-1);
$("#next").onclick = $(".next").onclick = () => move(1);
$("#repeat").onclick = () => setLoop(loop ? null : "change");
$("#mix").onchange = changeSource;
$("#rate").onchange = (e) => {
  audio.defaultPlaybackRate = audio.playbackRate = +e.target.value;
  $("#rateName").textContent = e.target.selectedOptions[0].text;
};
$("#sections").onchange = (e) => seek(+e.target.value ? score.starts[+e.target.value] : 0);
$("#seek").oninput = (e) => seek(+e.target.value);
$("#seek").onpointermove = (e) => {
  const box = e.target.getBoundingClientRect();
  const x = Math.max(0, Math.min(e.clientX - box.left, box.width));
  const t = (x / box.width) * score.duration;
  $("#preview").textContent = timeLabel(t) + " · " + shapeName(score.at(t).now);
  $("#preview").style.left = Math.min(box.width - 38, Math.max(38, x)) + "px";
  $("#preview").hidden = false;
};
$("#seek").onpointerleave = () => ($("#preview").hidden = true);
$("#paper").onclick = $("#tab").onclick = (e) => {
  const b = e.target.closest("[data-time]");
  if (b) seek(+b.dataset.time);
};
$("#back").onclick = () => seek(score.bars[Math.max(0, page - pageSize())].start);
$("#forward").onclick = () => seek(score.bars[page + pageSize()].start);
$("#parts").onclick = (e) => {
  const id = e.target.dataset.part;
  if (!id || part === id) return;
  part = id;
  if ($("#mix").value !== "song") changeSource();
  showView(view);
};
$$("nav button").forEach(
  (b) =>
    (b.onclick = () => {
      showView(b.dataset.view);
      location.hash = view;
    }),
);
window.onhashchange = () => {
  const name = location.hash.slice(1);
  if (views.includes(name) && name !== view) showView(name);
};
window.onresize = () => {
  page = lastBar = null;
  paint();
};
if (!document.fullscreenEnabled) $("#screen").hidden = true;
$("#screen").onclick = () =>
  document.fullscreenElement ? document.exitFullscreen() : document.documentElement.requestFullscreen();

function modal(title, html, handler) {
  $("#heading").textContent = title;
  $("#options").innerHTML = html;
  $("#options").onclick = (e) => {
    const button = e.target.closest("button");
    if (!button) return;
    menu.close();
    handler(button.value);
  };
  menu.showModal();
}
$("#close").onclick = () => menu.close();
menu.onclick = (e) => {
  if (e.target === menu) menu.close();
};
$("#choose").onclick = () =>
  modal(
    "Your songs",
    choices
      .map(
        (s) =>
          `<button value="${s.id}"><span class="cover">${cover(s)}</span><span>${s.title}<small>${s.credit}</small></span>${song.id === s.id ? icon("check") : timeLabel(s.seconds)}</button>`,
      )
      .join(""),
    (id) => {
      if (song.id !== id) loadSong(choices.find((s) => s.id === id));
    },
  );
$("#loopMenu").onclick = () =>
  modal(
    "Repeat a passage",
    [
      ["change", "This chord change"],
      ["bar", "This bar"],
      ["section", score.sections[score.at(time).section]],
      ["", "Loop off"],
    ]
      .map(
        ([id, label]) =>
          `<button value="${id}"><span>${label}</span>${(loop?.kind ?? "") === id ? icon("check") : ""}</button>`,
      )
      .join(""),
    (id) => setLoop(id),
  );
$("#help").onclick = () =>
  modal(
    "Playing with Raga",
    `
  <p>These guitar arrangements follow your local recordings. Shapes are relative to the capo. The smaller chord name gives concert pitch.</p>
  <p>Read diagrams from low E on the left. A circle means open, a cross means mute. Studio shows the picked notes with high e on top.</p>
  <p>Loop change repeats up to a bar on either side of the next change. Seeking outside the loop releases it.</p>
  <dl>${[
    ["Space", "Play or pause"],
    ["←  →", "Move between changes"],
    ["L", "Toggle loop"],
    ["1  2  3", "Stage, Sheet, Studio"],
    ["F", "Full screen"],
    ["?", "Show this guide"],
  ]
    .map(([k, d]) => `<div><dt>${d}</dt><dd><kbd>${k}</kbd></dd></div>`)
    .join("")}</dl>`,
  );
window.onkeydown = (e) => {
  if (menu.open || !score || e.metaKey || e.altKey || e.ctrlKey || e.target.matches("select")) return;
  if (e.target.matches("input") && e.key.startsWith("Arrow")) return;
  if (e.key === " " && e.target.matches("button:focus-visible") && e.target !== $("#play")) return;
  const action = {
    " ": "play",
    ArrowLeft: "prev",
    ArrowRight: "next",
    l: "repeat",
    f: "screen",
    "?": "help",
  }[e.key.toLowerCase()];
  if (action) {
    e.preventDefault();
    if (!e.repeat || e.key.startsWith("Arrow")) $("#" + action).click();
  }
  if (["1", "2", "3"].includes(e.key)) $$("nav button")[+e.key - 1].click();
};
if (!choices.length) {
  error(
    "No local charts found. From experiments/audio-guitar run uv run --locked python -m examples.practice_prototypes after rendering the practice mixes.",
  );
  document.querySelectorAll("button, select, input").forEach((el) => (el.disabled = true));
} else {
  const start = choices.find((s) => s.id === "sakhi");
  if (views.includes(location.hash.slice(1))) view = location.hash.slice(1);
  loadSong(start || choices[0], start ? practiceData.sakhi.bars[20].start : null);
}
