import type { Version } from "./api";

type Score = Version["performance"]["score"];
type Span = { start: number; end: number };

export function indexAt(spans: Span[], now: number) {
  let lo = 0,
    hi = spans.length;
  while (lo < hi) {
    const mid = (lo + hi) >>> 1;
    if (spans[mid].end <= now) lo = mid + 1;
    else hi = mid;
  }
  return lo;
}

const names = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"];
function pitch(note: string) {
  const natural = "C D EF G A B".indexOf(note[0]);
  return (natural + (note[1] === "#" ? 1 : note[1] === "b" ? -1 : 0) + 12) % 12;
}

export function shapeName(chord: string, capo: number) {
  if (chord === "N") return "N.C.";
  if (!capo) return chord;
  return chord.replace(
    /(^|\/)([A-G][#b]?)/g,
    (_, prefix, note) => prefix + names[(pitch(note) - capo + 12) % 12],
  );
}

const grips = new Map<string, [string, string]>([
  ["C", ["x32010", "032010"]],
  ["Cmaj7", ["x32000", "032000"]],
  ["C7", ["x32310", "032410"]],
  ["C/G", ["332010", "342010"]],
  ["Cadd9", ["x32033", "021034"]],
  ["D", ["xx0232", "000132"]],
  ["Dm", ["xx0231", "000231"]],
  ["D7", ["xx0212", "000213"]],
  ["Dsus4", ["xx0233", "000134"]],
  ["Dsus2", ["xx0230", "000130"]],
  ["D/F#", ["200232", "100243"]],
  ["E", ["022100", "023100"]],
  ["Em", ["022000", "023000"]],
  ["E7", ["020100", "020100"]],
  ["Em7", ["020000", "020000"]],
  ["F#m7", ["2x222x", "102340"]],
  ["Fmaj7", ["xx3210", "003210"]],
  ["G", ["320003", "320004"]],
  ["G7", ["320001", "320001"]],
  ["Gsus4", ["3x0013", "200013"]],
  ["A", ["x02220", "002340"]],
  ["Am", ["x02210", "002310"]],
  ["A7", ["x02020", "002030"]],
  ["Am7", ["x02010", "002010"]],
  ["Asus2", ["x02200", "002300"]],
  ["Asus4", ["x02230", "001230"]],
  ["B7", ["x21202", "021304"]],
  ["Bm7", ["x20202", "020304"]],
]);

const movable = new Map<string, [string, string, string, string]>([
  ["", ["133211", "134211", "x13331", "012341"]],
  ["m", ["133111", "134111", "x13321", "013421"]],
  ["7", ["131211", "131211", "x13131", "013141"]],
  ["m7", ["131111", "131111", "x13121", "013121"]],
  ["maj7", ["132211", "142311", "x13231", "013241"]],
]);
export function fingering(shape: string) {
  const root = shape.match(/^[A-G][#b]?/)?.[0];
  if (!root) return;
  const key = pitch(root);
  const quality = shape.slice(root.length);
  const open = grips.get(names[key] + quality);
  if (open) return { frets: open[0], fingers: open[1], base: 1, barre: -1 };
  const forms = movable.get(quality);
  if (!forms) return;
  const e = (key - 4 + 12) % 12 || 12,
    a = (key - 9 + 12) % 12 || 12;
  const n = e < a ? 0 : 2;
  return {
    frets: forms[n],
    fingers: forms[n + 1],
    base: Math.min(e, a),
    barre: n / 2,
  };
}

const alternateFingers = new Map([
  ["x32030", "032040"],
  ["320033", "210034"],
  ["022200", "012300"],
  ["024000", "013000"],
  ["x24200", "013200"],
  ["x20003", "010004"],
  ["x22000", "023000"],
  ["2x2200", "102300"],
]);

function voicing(shape: string, chord: NonNullable<Score["chords"]>[number]) {
  const standard = fingering(shape);
  const defaults =
    standard &&
    [...standard.frets].map((n) =>
      n === "x" ? -1 : n === "0" ? 0 : Number(n) + standard.base - 1,
    );
  const frets = chord.frets ?? defaults;
  if (!frets) return;
  const code = frets
    .map((n) => (n < 0 ? "x" : String(n)))
    .join(frets.some((n) => n >= 10) ? " " : "");
  const matches = defaults?.every((n, i) => frets[i] === n);
  const fingers =
    chord.fingers?.join("") ??
    (matches ? standard?.fingers : alternateFingers.get(code));
  const pressed = frets.filter((n) => n > 0);
  const base = Math.max(...frets) <= 4 ? 1 : Math.min(...pressed);
  return {
    frets,
    code,
    fingers,
    base,
    rows: Math.max(4, Math.max(...frets) - base + 1),
    barre: matches && !chord.fingers ? standard!.barre : -1,
  };
}

export function chartFor(score: Score, duration: number) {
  const chords = (score.chords ?? []).map((c) => {
    const shape = shapeName(c.chord, score.capo);
    return { ...c, shape, grip: voicing(shape, c) };
  });
  const sections = score.sections ?? [];
  const bars: (Span & { number: number })[] = [];
  let end = 0;
  score.measures.forEach((m, i) => {
    if (m.start > end) bars.push({ start: end, end: m.start, number: 0 });
    bars.push({ ...m, number: i + 1 });
    end = m.end;
  });
  if (end < duration) bars.push({ start: end, end: duration, number: 0 });
  const rows = bars.map((bar) => {
    const cells: (Span & { shape: string })[] = [];
    let at = bar.start;
    for (
      let i = indexAt(chords, at);
      i < chords.length && chords[i].start < bar.end;
      i++
    ) {
      const chord = chords[i];
      if (chord.start > at)
        cells.push({ start: at, end: chord.start, shape: "—" });
      at = Math.min(bar.end, chord.end);
      cells.push({
        start: Math.max(bar.start, chord.start),
        end: at,
        shape: chord.shape,
      });
    }
    if (at < bar.end) cells.push({ start: at, end: bar.end, shape: "—" });
    const section = sections[indexAt(sections, bar.start)];
    return {
      ...bar,
      cells,
      section: section?.start < bar.end ? section : undefined,
    };
  });
  return { chords, sections, rows };
}
export type Chart = ReturnType<typeof chartFor>;
