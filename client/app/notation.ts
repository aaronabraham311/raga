import type { Version } from "./api";
import { indexAt, type Chart } from "./harmony";

type Part = Pick<Version["performance"], "score" | "events">;
type Attack = Part["events"][number];
type Slot = { time: number; notes: Map<number, number>; label?: string };

function notationBar(
  m: Part["score"]["measures"][number],
  events: Attack[],
  capo: number,
  chords: Chart["chords"],
) {
  const duration = m.end - m.start;
  let grid = Math.max(16, m.denominator);
  let slots = new Map<number, Slot>();
  let size = 0;
  for (; grid <= 64; grid *= 2) {
    size = (grid * m.numerator) / m.denominator;
    slots = new Map();
    const tick = (t: number) =>
      Math.min(size - 1, Math.round(((t - m.start) * size) / duration));
    function slot(t: number) {
      const k = tick(t);
      let current = slots.get(k);
      if (!current) {
        current = { time: t, notes: new Map() };
        slots.set(k, current);
      }
      return current;
    }
    let conflict = false;
    for (const [t, s, f, , v] of events) {
      if (!v) continue;
      const current = slot(t);
      if (current.notes.has(s)) {
        conflict = true;
        break;
      }
      current.notes.set(s, f - capo);
    }
    for (
      let i = indexAt(chords, m.start);
      i < chords.length && chords[i].start < m.end;
      i++
    ) {
      const chord = chords[i],
        current = slot(Math.max(chord.start, m.start));
      if (current.label) {
        conflict = true;
        break;
      }
      current.label = chord.shape;
    }
    if (!conflict) break;
  }
  if (grid > 64) throw Error("Too dense for a 64th-note grid");
  const ringing = new Map<number, number>();
  let lastAttack = -1;
  for (const [index, [t, string, , length, velocity]] of events.entries()) {
    const tick = Math.min(
      size - 1,
      Math.round(((t - m.start) * size) / duration),
    );
    if (velocity) {
      lastAttack = tick;
      ringing.set(
        string,
        Math.max(
          tick + 1,
          Math.round(((t + length - m.start) * size) / duration),
        ),
      );
    } else ringing.set(string, tick);
    const end = Math.max(...ringing.values());
    const next = events[index + 1]?.[0] ?? m.end;
    if (
      lastAttack >= 0 &&
      end > lastAttack &&
      end < Math.round(((next - m.start) * size) / duration) &&
      !slots.has(end)
    )
      slots.set(end, {
        time: m.start + (end * duration) / size,
        notes: new Map(),
      });
  }
  const tokens: string[] = [],
    times: number[] = [];
  let k = 0;
  while (k < size) {
    const current = slots.get(k);
    const notes = current
      ? Array.from(current.notes, ([s, f]) => f + "." + s)
      : [];
    const head = notes.length ? "(" + notes.join(" ") + ")" : "r";
    let span = 1;
    while (k + span < size && !slots.has(k + span) && span < grid) span++;
    const effects: string[] = [];
    const power = 2 ** Math.floor(Math.log2(span));
    if (span === power * 1.5) effects.push("d");
    else span = power;
    if (current?.label) effects.push('txt "' + current.label + '"');
    tokens.push(
      head +
        "." +
        grid / power +
        (effects.length ? "{" + effects.join(" ") + "}" : ""),
    );
    times.push(current?.time ?? m.start + (k * duration) / size);
    k += span;
  }
  return {
    text: "\\ts " + m.numerator + " " + m.denominator + " " + tokens.join(" "),
    times,
  };
}

export function notation(part: Part, chart: Chart) {
  const { score, events } = part;
  const first = score.measures[0];
  const bpm = Math.round(
    (240 * first.numerator) / first.denominator / (first.end - first.start),
  );
  let at = 0;
  const bars = score.measures.map((m) => {
    while (at < events.length && events[at][0] < m.start) at++;
    const from = at;
    while (at < events.length && events[at][0] < m.end) at++;
    return notationBar(m, events.slice(from, at), score.capo, chart.chords);
  });
  return {
    text: [
      "\\tempo " + Math.min(400, Math.max(1, bpm)),
      '\\track "Acoustic guitar"',
      "\\instrument 25",
      "\\capo " + score.capo,
      "\\tuning E4 B3 G3 D3 A2 E2",
      bars.map((b) => b.text).join(" | "),
    ].join("\n"),
    starts: bars.map((b) => b.times),
  };
}
