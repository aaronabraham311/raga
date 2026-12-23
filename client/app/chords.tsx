import { Fragment, memo, useEffect, useRef } from "react";
import { indexAt, type Chart } from "./harmony";
import { time, type Version } from "./api";

type Change = Chart["chords"][number];

function Diagram({ change }: { change: Change }) {
  const { shape, grip } = change;
  if (!grip) return shape === "N.C." ? null : <small>Shape unavailable</small>;
  const { frets, fingers, base, barres, rows } = grip;
  const label = frets
    .map((n, i) =>
      n < 0
        ? "mute"
        : n === 0
          ? "open"
          : "fret " + n + (fingers ? " finger " + fingers[i] : ""),
    )
    .join(", ");
  return (
    <svg
      viewBox={`0 0 124 ${30 + 20 * rows}`}
      role="img"
      aria-label={shape + " low to high, " + label}
      className="grip"
    >
      <title>
        {shape} · {grip.code} · Saved frets ·{" "}
        {fingers ? "Saved fingers" : "Finger numbers not saved"}
      </title>
      <g fill="none" stroke="currentColor">
        {Array.from({ length: rows + 1 }, (_, i) => (
          <path
            key={i}
            strokeWidth={!i && base === 1 ? 3 : 1}
            d={"M22 " + (22 + 20 * i) + "h90"}
          />
        ))}
        {[0, 1, 2, 3, 4, 5].map((i) => (
          <path key={i} d={"M" + (22 + i * 18) + " 22v" + rows * 20} />
        ))}
      </g>
      {base > 1 && (
        <text x={9} y={36} fill="currentColor">
          {base}
        </text>
      )}
      {barres.map((barre) => (
        <path
          key={barre.from}
          d={`M${22 + 18 * barre.from} ${32 + 20 * (barre.fret - base)}H${22 + 18 * barre.to}`}
          stroke="var(--lime)"
          strokeWidth="16"
          strokeLinecap="round"
        />
      ))}
      {frets.map((n, i) => {
        const x = 22 + 18 * i,
          y = 32 + 20 * (n - base);
        return n <= 0 ? (
          <text key={i} x={x} y={14} fill="currentColor">
            {n < 0 ? "×" : "○"}
          </text>
        ) : (
          <g key={i}>
            <circle cx={x} cy={y} r={8} fill="var(--lime)" />
            <text x={x} y={y + 4} fill="#18191f">
              {fingers?.[i]}
            </text>
          </g>
        );
      })}
    </svg>
  );
}

export const ChordSheet = memo(function ChordSheet({
  chart,
  selected,
  ready,
  seek,
}: {
  chart: Chart;
  selected: number;
  ready: boolean;
  seek: (t: number) => void;
}) {
  const container = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = container.current!;
    const active = el.querySelector<HTMLElement>('[aria-current="true"]');
    if (!active) return;
    const top =
      active.getBoundingClientRect().top - el.getBoundingClientRect().top;
    if (top < 0 || top + active.offsetHeight > el.clientHeight)
      el.scrollTop = Math.max(0, el.scrollTop + top - 52);
  }, [selected]);
  return (
    <>
      <div className="print-grips">
        {Array.from(
          new Map(
            chart.chords
              .filter((c) => c.grip)
              .map((c) => [
                c.shape + " " + c.grip!.code + " " + c.grip!.fingers,
                c,
              ]),
          ),
        ).map(([key, change]) => (
          <figure key={key}>
            <figcaption>{change.shape}</figcaption>
            <Diagram change={change} />
            <code>{change.grip?.code}</code>
            {!change.grip?.fingers && <small>Finger numbers not saved</small>}
          </figure>
        ))}
      </div>
      <div className="chord-sheet" ref={container} aria-label="Chord chart">
        {chart.rows.map((row, i) => (
          <Fragment key={row.start}>
            {row.section && row.section !== chart.rows[i - 1]?.section && (
              <button
                disabled={!ready}
                className="section-title"
                onClick={() => seek(row.section!.start)}
              >
                {row.section.name} <span>{time(row.section.start)}</span>
              </button>
            )}
            <div className="chart-bar">
              <small>{row.number || "Free"}</small>
              {row.cells.map((cell) => (
                <button
                  key={cell.start}
                  disabled={!ready}
                  aria-label={
                    (row.number ? "Measure " + row.number : "Unmetered") +
                    " · " +
                    (cell.shape === "—" ? "Unlabelled" : cell.shape) +
                    " at " +
                    time(cell.start, true)
                  }
                  onClick={() => seek(cell.start)}
                  aria-current={selected === cell.start}
                  style={{
                    flexGrow: (cell.end - cell.start) / (row.end - row.start),
                  }}
                >
                  {cell.shape}
                </button>
              ))}
            </div>
          </Fragment>
        ))}
      </div>
    </>
  );
});

export function Cue({
  part,
  chart,
  now,
}: {
  part: Version["performance"];
  chart: Chart;
  now: number;
}) {
  const { chords } = chart;
  const i = indexAt(chords, now);
  const current = chords[i]?.start <= now ? chords[i] : undefined;
  const next = chords[current ? i + 1 : i];
  const future = [];
  const measures = part.score.measures;
  const markers = [];
  for (
    let k = indexAt(measures, now);
    k < measures.length && measures[k].start < now + 4;
    k++
  ) {
    const m = measures[k];
    if (m.start >= now)
      markers.push(
        <i key={m.start} style={{ left: (m.start - now) * 25 + "%" }}>
          <span>{k + 1}</span>
        </i>,
      );
  }
  for (let j = i; j < chords.length && chords[j].start < now + 4; j++) {
    const chord = chords[j];
    future.push(
      <b
        className="incoming"
        data-playing={chord === current}
        key={j}
        style={{
          left: Math.max(0, chord.start - now) * 25 + "%",
          width: (chord.end - Math.max(now, chord.start)) * 25 + "%",
        }}
      >
        {chord.shape}
      </b>,
    );
  }
  return (
    <div className="cue">
      <div className="grip-now" key={current?.start ?? -1}>
        {current && <Diagram change={current} />}
        <div>
          <small>Now</small>
          <strong data-testid="shape">{current?.shape ?? "—"}</strong>
          {current?.grip && <code>{current.grip.code}</code>}
          {current?.grip && !current.grip.fingers && (
            <small>Finger numbers not saved</small>
          )}
          <small>
            {current?.chord === "N"
              ? "No chord"
              : current && part.score.capo
                ? "Sounds " + current.chord
                : !current
                  ? "Unlabelled"
                  : ""}
          </small>
        </div>
      </div>
      <div className="cue-track">
        {next && <div className="cue-heading">Next {next.shape}</div>}
        <div className="lanes metered">
          <div className="chord-run" aria-hidden="true">
            {future}
          </div>
          <div className="measure-lines" aria-hidden="true">
            {markers}
          </div>
        </div>
      </div>
    </div>
  );
}
