import { useMemo } from "react";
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

export function Stage({ version, now }: { version: Version; now: number }) {
  const { events, score, metrics } = version.performance;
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
    if (current) sounding = true;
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
    <section className="stage" aria-label="Live guitar part">
      <div className="wrap">
        <div className="stage-head">
          <span>String</span>
          <span>Now</span>
          <span>Upcoming frets</span>
        </div>
        <div className="lanes">{lanes}</div>
        <div className="stage-foot">
          <span>{sounding ? "Active frets" : "Rest"}</span>
          <span>
            {score.capo ? "Capo " + score.capo : "No capo"} · Absolute frets
          </span>
        </div>
      </div>
    </section>
  );
}
