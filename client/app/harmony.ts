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

function voicing(chord: NonNullable<Score["chords"]>[number]) {
  const frets = chord.frets;
  if (!frets) return;
  const code = frets
    .map((n) => (n < 0 ? "x" : String(n)))
    .join(frets.some((n) => n >= 10) ? " " : "");
  const fingers = chord.fingers?.join("");
  const barres = [1, 2, 3, 4].flatMap((finger) => {
    const strings =
      chord.fingers?.flatMap((f, i) => (f === finger ? [i] : [])) ?? [];
    return strings.length > 1
      ? [
          {
            from: strings[0],
            to: strings[strings.length - 1],
            fret: frets[strings[0]],
          },
        ]
      : [];
  });
  const pressed = frets.filter((n) => n > 0);
  const base = Math.max(...frets) <= 4 ? 1 : Math.min(...pressed);
  return {
    frets,
    code,
    fingers,
    base,
    rows: Math.max(4, Math.max(...frets) - base + 1),
    barres,
  };
}

export function chartFor(score: Score, duration: number) {
  const chords = (score.chords ?? []).map((c) => {
    const shape = shapeName(c.chord, score.capo);
    return { ...c, shape, grip: voicing(c) };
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
