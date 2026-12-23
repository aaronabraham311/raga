import { Maximize2, Minimize2 } from "lucide-react";
import { ChordSheet, Cue } from "./chords";
import { chartFor, indexAt } from "./harmony";
import { Tab } from "./tab";
import { useMemo, useState, useCallback, useRef, useEffect } from "react";
import type { Version } from "./api";

type Event = Version["performance"]["events"][number];
function strings(events: Event[]) {
  const rows = Array.from(
    { length: 6 },
    () => [] as { start: number; end: number; fret: number }[],
  );
  for (const [t, s, fret, duration, velocity] of events) {
    const row = rows[s - 1];
    const last = row.at(-1);
    if (last) last.end = Math.min(t, last.end);
    if (velocity > 0) row.push({ start: t, end: t + duration, fret });
  }
  return rows;
}

export function Stage({
  version,
  now,
  ready,
  seek,
}: {
  version: Version;
  now: number;
  ready: boolean;
  seek: (time: number) => void;
}) {
  const { events, score, metrics } = version.performance;
  const measures = score.measures;
  const chart = useMemo(
    () => chartFor(score, metrics.duration),
    [score, metrics.duration],
  );
  const [mode, select] = useState(chart.chords.length ? "Chords" : "Tab");
  const [expanded, setExpanded] = useState(false);
  useEffect(() => {
    if (!expanded) return;
    function restore(event: KeyboardEvent) {
      if (
        event.key === "Escape" &&
        !event.defaultPrevented &&
        !document.querySelector("dialog[open]")
      )
        setExpanded(false);
    }
    window.addEventListener("keydown", restore);
    return () => window.removeEventListener("keydown", restore);
  }, [expanded]);
  const row = chart.rows[indexAt(chart.rows, now)];
  const selected = row?.cells[indexAt(row.cells, now)]?.start ?? -1;
  const section = chart.sections[indexAt(chart.sections, now)];
  const jump = useRef(seek);
  useEffect(() => {
    jump.current = seek;
  }, [seek]);
  const go = useCallback((t: number) => jump.current(t), []);
  const active: React.ReactNode[] = [];
  const at = indexAt(measures, now);
  const measureIndex = measures[at]?.start <= now ? at : -1;
  const currentMeasure = measures[measureIndex];
  const rows = useMemo(() => strings(events), [events]);
  let sounding = false;
  const lanes = rows.map((notes, i) => {
    // Skip expired notes without walking the entire song on every frame.
    let lo = 0,
      hi = notes.length;
    while (lo < hi) {
      const mid = (lo + hi) >>> 1;
      if (notes[mid].end <= now) lo = mid + 1;
      else hi = mid;
    }
    const current =
      now < metrics.duration && notes[lo]?.start <= now ? notes[lo] : null;
    if (current) {
      sounding = true;
      active.push(
        <b
          key={i}
          aria-label={
            "String " +
            (i + 1) +
            ", fret " +
            current.fret +
            " absolute, " +
            (current.fret - score.capo) +
            " relative"
          }
        >
          {i + 1}·{current.fret - score.capo}
        </b>,
      );
    }
    if (mode !== "Live") return null;
    const upcoming = [];
    for (let k = lo; k < notes.length && notes[k].start < now + 4; k++) {
      const note = notes[k];
      if (note === current || now >= metrics.duration) continue;
      upcoming.push(
        <span
          className="note"
          key={note.start}
          style={{
            left: (note.start - now) * 25 + "%",
            width: (note.end - note.start) * 25 + "%",
          }}
        >
          <b>{note.fret}</b>
        </span>,
      );
    }
    return (
      <div key={i} className="lane">
        <span className="string">{i + 1}</span>
        <div className="track">{upcoming}</div>
        <strong
          aria-label={
            "String " +
            (i + 1) +
            (current ? ", fret " + current.fret : ", resting")
          }
          className={current ? "hit" : ""}
        >
          {current?.fret ?? ""}
        </strong>
      </div>
    );
  });
  return (
    <section
      className="stage"
      data-expanded={expanded}
      aria-label="Live guitar part"
    >
      <div className="wrap">
        <div className="measure-position">
          <div className="view-select" role="group" aria-label="Practice view">
            {["Chords", "Tab", "Live"].map((name) => (
              <button
                key={name}
                aria-pressed={mode === name}
                onClick={() => {
                  select(name);
                  if (name !== "Tab") setExpanded(false);
                }}
              >
                {name}
              </button>
            ))}
          </div>
          <span data-testid="measure-position">
            {currentMeasure
              ? `Measure ${measureIndex + 1} of ${measures.length} · ${currentMeasure.numerator}/${currentMeasure.denominator}`
              : now < measures[0].start
                ? "Before first measure"
                : now >= measures.at(-1)!.end
                  ? "After last measure"
                  : "Between measures"}
          </span>
          {mode === "Tab" && (
            <button
              className="tab-size"
              aria-expanded={expanded}
              onClick={() => setExpanded(!expanded)}
            >
              {expanded ? <Minimize2 size={16} /> : <Maximize2 size={16} />}
              {expanded ? "Restore tab" : "Expand tab"}
            </button>
          )}
          {mode === "Chords" && chart.chords.length > 0 && (
            <button className="print-chart" onClick={() => window.print()}>
              Print chart
            </button>
          )}
          {chart.sections.length > 0 && (
            <label className="picker">
              {section?.start <= now ? section.name : "Sections"} ▾
              <select
                aria-label="Jump to section"
                value={section?.start <= now ? section.start : ""}
                disabled={!ready}
                onChange={(e) => seek(+e.target.value)}
              >
                <option value="" disabled>
                  Jump to section
                </option>
                {chart.sections.map((s) => (
                  <option key={s.start} value={s.start}>
                    {s.name}
                  </option>
                ))}
              </select>
            </label>
          )}
          <label className="picker">
            Jump to measure
            <select
              aria-label="Jump to measure"
              disabled={!ready}
              value={measureIndex < 0 ? "" : measureIndex}
              onChange={(e) => seek(measures[+e.target.value].start)}
            >
              <option value="" disabled>
                Choose measure
              </option>
              {measures.map((m, i) => (
                <option value={i} key={m.start}>
                  {i + 1} · {m.numerator}/{m.denominator}
                </option>
              ))}
            </select>
          </label>
        </div>
        {mode === "Live" ? (
          <>
            <div className="stage-head">
              <span>String</span>
              <span>Now</span>
              <span>Upcoming frets</span>
            </div>
            <div className="lanes metered">
              <div className="measure-lines" aria-hidden="true">
                {measures.flatMap((m, i) => [
                  m.start >= now && m.start < now + 4 && (
                    <i
                      key={"start" + i}
                      style={{ left: (m.start - now) * 25 + "%" }}
                    >
                      <span>{i + 1}</span>
                    </i>
                  ),
                  m.end !== measures[i + 1]?.start &&
                    m.end >= now &&
                    m.end < now + 4 && (
                      <i
                        key={"end" + i}
                        style={{ left: (m.end - now) * 25 + "%" }}
                      />
                    ),
                ])}
              </div>
              {lanes}
            </div>
          </>
        ) : (
          <>
            {chart.chords.length ? (
              <Cue
                part={version.performance}
                chart={chart}
                now={now}
                live={
                  sounding ? (
                    <span className="live-frets">String · fret {active}</span>
                  ) : (
                    "Rest"
                  )
                }
              />
            ) : (
              <p className="missing-chords">
                No chord labels saved for this version. Tab and Live use the
                original notes.
              </p>
            )}
            {mode === "Chords" ? (
              chart.chords.length > 0 && (
                <ChordSheet
                  chart={chart}
                  selected={selected}
                  seek={go}
                  ready={ready}
                />
              )
            ) : (
              <Tab
                part={version.performance}
                chart={chart}
                now={now}
                measure={measureIndex}
                seek={go}
              />
            )}
          </>
        )}
        <div className="stage-foot">
          <span>
            {mode === "Live"
              ? sounding
                ? "Active frets"
                : "Rest"
              : mode === "Tab"
                ? currentMeasure
                  ? "Rounded rhythm · Tap a note to seek"
                  : "Outside tab · See Live"
                : "Fingers 1–4 · ○ Open · × Mute"}
          </span>
          <span>
            {score.capo ? "Capo " + score.capo : "No capo"} ·{" "}
            {mode === "Live"
              ? "Absolute frets"
              : score.capo
                ? "Relative frets"
                : "Standard tuning"}
          </span>
        </div>
      </div>
    </section>
  );
}
