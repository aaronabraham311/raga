import { test, expect } from "@playwright/test";
import { importer, Settings } from "@coderline/alphatab";
import { chartFor, shapeName } from "../app/harmony";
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

test("synthetic 100-bar score keeps capo-relative attacks and rests", () => {
  const original = parse(
    String.raw`\tempo 120
\capo 1
\tuning E4 B3 G3 D3 A2 E2
` +
      Array.from({ length: 100 }, (_, i) =>
        i % 5 === 0
          ? String.raw`\ts 7 8 r.2{d} r.8`
          : String.raw`\ts 7 8 (0.6 2.5).8 r.8 (3.2).8 r.2`,
      ).join(" | "),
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
  const score = {
    capo: original.capo,
    guide: "Synthetic notation fixture",
    measures,
  };
  const rendered = parse(
    notation({ score, events }, chartFor(score, 350)).text,
  );
  expect(rendered.capo).toBe(1);
  expect(rendered.bars).toHaveLength(100);
  expect(attacks(rendered)).toEqual(attacks(original));
  expect(attacks(rendered)[0]).toEqual([]);
  expect(attacks(rendered)[1]).toEqual([
    [
      0,
      [
        [1, 0],
        [2, 2],
      ],
    ],
    [960, [[5, 3]]],
  ]);
});

test("shape names account for capo and slash-chord bass", () => {
  expect(shapeName("Fm", 1)).toBe("Em");
  expect(shapeName("Dbadd9", 1)).toBe("Cadd9");
  expect(shapeName("Fm/C", 1)).toBe("Em/B");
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
  expect(chart.chords.every((chord) => !chord.grip)).toBe(true);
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

test("chord names never supply unsaved shapes or fingers", () => {
  const score = {
    capo: 0,
    guide: "Existing saved arrangement",
    measures: [{ start: 0, end: 4, numerator: 4, denominator: 4 }],
    chords: [
      { start: 0, end: 1, chord: "Em" },
      { start: 1, end: 2, chord: "F" },
      { start: 2, end: 3, chord: "Em", frets: [0, 2, 2, 0, 0, 0] },
      { start: 3, end: 4, chord: "G", frets: [3, 2, 0, 0, 3, 3] },
    ],
  };
  const chords = chartFor(score, 4).chords;
  expect(chords.slice(0, 2).map((c) => c.grip)).toEqual([undefined, undefined]);
  expect(chords.slice(2).map((c) => c.grip?.fingers)).toEqual([
    undefined,
    undefined,
  ]);
  expect(chords.slice(2).map((c) => c.grip?.code)).toEqual([
    "022000",
    "320033",
  ]);
});

test("saved shapes and finger numbers drive diagrams without changing tab attacks", () => {
  const score = {
    capo: 1,
    guide: "Fixture",
    measures: [{ start: 0, end: 4, numerator: 4, denominator: 4 }],
    chords: [
      {
        start: 0,
        end: 1,
        chord: "Dbadd9",
        frets: [-1, 3, 2, 0, 3, 0],
        fingers: [0, 2, 1, 0, 3, 0],
      },
      { start: 1, end: 2, chord: "Dbadd9" },
      { start: 2, end: 3, chord: "Fm/C", frets: [-1, 2, 2, 0, 0, 0] },
      { start: 3, end: 4, chord: "Fm", frets: [12, 14, 14, 12, 12, 12] },
    ],
  };
  const chart = chartFor(score, 4);
  expect(
    chart.chords.map((c) => [c.shape, c.grip?.code, c.grip?.fingers]),
  ).toEqual([
    ["Cadd9", "x32030", "021030"],
    ["Cadd9", undefined, undefined],
    ["Em/B", "x22000", undefined],
    ["Em", "12 14 14 12 12 12", undefined],
  ]);
  expect(chart.chords[3].grip?.base).toBe(12);
  const staff = parse(
    notation(
      {
        score,
        events: [
          [0, 1, 1, 0.8, 0.6],
          [1, 1, 4, 0.8, 0.6],
        ],
      },
      chart,
    ).text,
  );
  expect(
    staff.bars[0].voices[0].beats.filter((b) => b.text).map((b) => b.text),
  ).toEqual(["Cadd9", "Cadd9", "Em/B", "Em"]);
  expect(
    staff.bars[0].voices[0].beats.flatMap((b) => b.notes.map((n) => n.fret)),
  ).toEqual([0, 3]);
});

test("saved assignments cover slash chords, partial shapes and barres", () => {
  const changes = [
    {
      chord: "B7/D#",
      frets: [-1, -1, 1, 2, 0, 2],
      fingers: [0, 0, 1, 2, 0, 3],
    },
    { chord: "D/F#", frets: [2, -1, 0, 2, 3, 2], fingers: [1, 0, 0, 2, 4, 3] },
    { chord: "Gmaj7", frets: [3, 2, 0, 0, 0, 2], fingers: [3, 2, 0, 0, 0, 1] },
    { chord: "Eb", frets: [-1, -1, 1, 3, 4, 3], fingers: [0, 0, 1, 2, 4, 3] },
    { chord: "F", frets: [-1, -1, 3, 2, 1, 1], fingers: [0, 0, 3, 2, 1, 1] },
    { chord: "E/G#", frets: [4, -1, 2, 4, 0, 0], fingers: [3, 0, 1, 4, 0, 0] },
  ];
  const chart = chartFor(
    {
      capo: 0,
      guide: "Synthetic saved assignments",
      measures: [{ start: 0, end: 6, numerator: 6, denominator: 4 }],
      chords: changes.map((c, i) => ({ ...c, start: i, end: i + 1 })),
    },
    6,
  );
  expect(chart.chords.map((c) => c.grip?.fingers)).toEqual(
    changes.map((c) => c.fingers.join("")),
  );
  expect(chart.chords[4].grip?.barres).toEqual([{ from: 4, to: 5, fret: 1 }]);
});
