import { test, expect } from "@playwright/test";
import { importer, Settings } from "@coderline/alphatab";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { chartFor, shapeName, fingering } from "../app/harmony";
import type { Version } from "../app/api";
import { notation } from "../app/notation";

function parse(tex: string) {
  const reader = new importer.AlphaTexImporter();
  reader.initFromString(tex, new Settings());
  return reader.readScore().tracks[0].staves[0];
}

function attacks(staff: ReturnType<typeof parse>) {
  return staff.bars.map((b) =>
    b.voices[0].beats
      .filter((beat) => beat.notes.length)
      .map((beat) => [
        beat.playbackStart,
        beat.notes.map((n) => [n.string, n.fret]).sort(),
      ]),
  );
}

test("Sakhi's 100 bars keep the experiment's capo-relative attacks", () => {
  const root = resolve(__dirname, "../../experiments/audio-guitar/artifacts");
  const original = parse(readFileSync(resolve(root, "sakhi.atex"), "utf8"));
  const source = JSON.parse(
    readFileSync(resolve(root, "sakhi-chart.json"), "utf8"),
  );
  const events: Version["performance"]["events"] = [];
  const measures = original.bars.map((bar, i) => {
    const start = i * 3.5;
    for (const beat of bar.voices[0].beats) {
      for (const note of beat.notes) {
        events.push([
          start + beat.playbackStart / 960,
          7 - note.string,
          note.fret + original.capo,
          beat.playbackDuration / 960,
          0.6,
        ]);
      }
    }
    return { start, end: start + 3.5, numerator: 7, denominator: 8 };
  });
  const score = { capo: original.capo, guide: "Sakhi", measures };
  const rendered = parse(
    notation({ score, events }, chartFor(score, 350)).text,
  );
  expect(rendered.capo).toBe(1);
  expect(rendered.bars).toHaveLength(100);
  expect(attacks(rendered)).toEqual(attacks(original));
  for (const [name, [chord, frets]] of Object.entries<[string, string]>(
    source.shapes,
  )) {
    expect(shapeName(chord, 1)).toBe(name);
    expect(fingering(name)?.frets).toBe(frets);
  }
});

test("chart separates held chords, unlabelled time and no chord", () => {
  const score = {
    capo: 2,
    guide: "Fixture",
    measures: [0, 1].map((start) => ({
      start,
      end: start + 1,
      numerator: 4,
      denominator: 4,
    })),
    chords: [
      { start: 0, end: 1.25, chord: "D/A" },
      { start: 1.5, end: 2, chord: "N" },
    ],
  };
  const chart = chartFor(score, 2);
  expect(chart.rows[1].cells.map((c) => [c.start, c.end, c.shape])).toEqual([
    [1, 1.25, "C/G"],
    [1.25, 1.5, "—"],
    [1.5, 2, "N.C."],
  ]);
  expect(fingering("G13")).toBeUndefined();
  const part = notation(
    {
      score,
      events: [
        [0, 1, 3, 0.25, 0.8],
        [0, 2, 2, 0.25, 0.8],
        [0.5, 3, 2, 0.5, 0],
      ],
    },
    chart,
  );
  const staff = parse(part.text);
  const beats = staff.bars[0].voices[0].beats;
  expect(beats[0].text).toBe("C/G");
  expect(beats[0].playbackDuration).toBe(960);
  expect(beats[1].isRest).toBe(true);
  expect(staff.bars[1].voices[0].beats.some((b) => b.text === "N.C.")).toBe(
    true,
  );
});

test("movable chord diagrams spell their chords in standard tuning", () => {
  const roots = [
    "C",
    "C#",
    "D",
    "Eb",
    "E",
    "F",
    "F#",
    "G",
    "Ab",
    "A",
    "Bb",
    "B",
  ];
  for (const [suffix, intervals] of Object.entries({
    "": [0, 4, 7],
    m: [0, 3, 7],
    "7": [0, 4, 7, 10],
    m7: [0, 3, 7, 10],
    maj7: [0, 4, 7, 11],
  })) {
    roots.forEach((name, i) => {
      const { frets, fingers, base } = fingering(name + suffix)!;
      const notes = new Set<number>();
      [...frets].forEach((f, string) => {
        if (f === "x") return;
        expect(+fingers[string] > 0).toBe(f !== "0");
        notes.add(
          ([4, 9, 2, 7, 11, 4][string] + base - 1 + Number(f) + 12 - i) % 12,
        );
      });
      const expected = name + suffix === "C7" ? [0, 4, 10] : intervals;
      expect(notes, name + suffix).toEqual(new Set(expected));
    });
  }
});
