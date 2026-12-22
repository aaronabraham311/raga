// Keep every view on the source recording's clock. The fret codes run low E to high e.
function makeScore(data) {
  const { bars, duration, sections, step, groups } = data;
  const size = groups.reduce((a, b) => a + b);
  const barSeconds = step * size;
  const end = Math.min(duration, bars.at(-1).start + barSeconds);
  const rests = (time) => ({ time, shape: "-", chord: "N", frets: null });
  const starts = sections.map((_, i) => bars.find((b) => b.section === i).start);
  const events = [rests(0)];
  for (const bar of bars) {
    for (const change of bar.changes) {
      if (change.time < duration && change.shape !== events.at(-1).shape) events.push(change);
    }
  }
  if (end < duration && events.at(-1).shape !== "-") events.push(rests(end));

  function at(time) {
    const index = Math.max(
      0,
      events.findLastIndex((e) => e.time <= time + 0.00001),
    );
    const bar = bars.findLastIndex((b) => b.start <= time + 0.00001);
    const section = bars[bar]?.section ?? 0;
    const count = time < end && bar >= 0 ? Math.floor((time - bars[bar].start + 0.00001) / step) : -1;
    return { bar, section, index, count, now: events[index], next: events[index + 1] };
  }

  function range(time, kind) {
    const { bar, section, index } = at(time);
    if (kind === "section") return [section ? starts[section] : 0, starts[section + 1] ?? duration];
    if (kind === "bar") return [bars[bar]?.start ?? 0, bars[bar + 1]?.start ?? duration];
    // Keep the lead-in short when the same chord lasts for many bars.
    const next = events[index + 1]?.time ?? duration;
    const start = Math.max(events[index].time, next - barSeconds);
    return [start, Math.min(events[index + 2]?.time ?? duration, next + barSeconds)];
  }
  return { ...data, at, events, starts, range, size, barSeconds, end };
}

function shapeName(e) {
  return !e ? "End" : e.shape === "-" ? "Rest" : e.shape;
}

function diagram(e) {
  if (!e || e.shape === "-") return "";
  if (!e.frets || !/^[0-5x]{6}$/.test(e.frets)) return "<small>Shape unavailable</small>";
  const n = e.frets.includes("5") ? 5 : 4;
  const height = n * 22 + 28;
  let lines = "";
  let dots = "";
  for (let i = 0; i <= n; i++) {
    const y = 22 + i * 22;
    lines += `<path d="M8 ${y}h110" stroke-width="${i ? 1.35 : 4}"/>`;
  }
  [...e.frets].forEach((f, i) => {
    const x = 8 + i * 22;
    lines += `<path d="M${x} 22v${n * 22}" stroke-width="${1.95 - i * 0.18}"/>`;
    if (f === "x") dots += `<path d="M${x - 4} 4l8 8m0-8l-8 8" stroke-width="1.9"/>`;
    else if (f === "0") dots += `<circle cx="${x}" cy="8" r="4" stroke-width="1.8"/>`;
    else dots += `<circle cx="${x}" cy="${11 + 22 * f}" r="8" stroke="none" fill="var(--dot)"/>`;
  });
  return `<svg role="img" aria-label="${e.shape}, low to high ${[...e.frets].join(" ")}" viewBox="0 0 126 ${height}" fill="none" stroke="currentColor" stroke-linecap="round"><g opacity=".82">${lines}</g>${dots}</svg>`;
}

function timeLabel(t) {
  return Math.floor(t / 60) + ":" + String(Math.floor(t % 60)).padStart(2, "0");
}

function sheetMarkup(score) {
  return score.sections
    .map((name, s) => {
      let cells = "";
      score.bars.forEach((bar, i) => {
        if (bar.section !== s) return;
        const buttons = bar.changes
          .map((c) => {
            const count = score.size === 8 ? (c.count + 1) / 2 : c.count;
            const cue = count === 1 ? "" : `<sup>${String(count).replace(".5", "&amp;")}</sup>`;
            return `<button data-time="${c.time}" title="${timeLabel(c.time)} · ${shapeName(c)}">${c.shape === "-" ? "–" : c.shape}${cue}</button>`;
          })
          .join("");
        cells += `<div class="cell" data-bar="${i}"><small>${i + 1}</small>${buttons}</div>`;
      });
      return `<article><button data-time="${score.starts[s]}"><b>${name}</b><time>${timeLabel(score.starts[s])}</time></button><div class="grid">${cells}</div></article>`;
    })
    .join("");
}

function tabMarkup(score, part, first, length) {
  let html = '<div class="strings">' + [..."eBGDAE"].map((x) => `<span>${x}</span>`).join("") + "</div>";
  const units = part === "lead" ? 24 : score.size * 2;
  for (let i = first; i < Math.min(score.bars.length, first + length); i++) {
    const bar = score.bars[i];
    const notes = score.tabs[part][i]
      .map(([offset, frets]) => {
        const t = bar.start + (offset / units) * score.barSeconds;
        const pos = 4 + (92 * offset) / units;
        const numbers = [...frets]
          .map((x, j) => (x === "-" ? "" : `<span style="--row:${j}">${x}</span>`))
          .join("");
        return `<button data-time="${t}" style="left:${pos}%" aria-label="Bar ${i + 1}, ${timeLabel(t)}, ${frets === "------" ? "rest" : [...frets].join(" ")}">${numbers || "<em>–</em>"}</button>`;
      })
      .join("");
    const chords = bar.changes
      .map(
        (c) =>
          `<b style="left:${4 + (92 * (c.count - 1)) / score.size}%">${c.shape === "-" ? "–" : c.shape}</b>`,
      )
      .join("");
    html += `<div class="measure" data-bar="${i}"><small>${i + 1}</small>${chords}${notes}</div>`;
  }
  return html;
}
