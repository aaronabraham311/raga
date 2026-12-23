import { useRef, useState } from "react";
import { time } from "./api";
import type { Passage, useAudio } from "./audio";

export function Waveform({
  audio,
  onLoop,
}: {
  audio: ReturnType<typeof useAudio>;
  onLoop: (passage: Passage) => void;
}) {
  const { now, duration, loop } = audio;
  const drag = useRef<{
    pointer: number;
    x: number;
    left: number;
    width: number;
    start: number;
    moved: boolean;
  } | null>(null);
  const [draft, preview] = useState<Passage>();
  const [pointerFocus, setPointerFocus] = useState(false);
  const region = draft ?? loop;
  function position(x: number, left: number, width: number) {
    return Math.max(0, Math.min(duration, ((x - left) / width) * duration));
  }
  function cancel() {
    drag.current = null;
    preview(undefined);
  }
  return (
    <div className="wave" data-pointer={pointerFocus || undefined}>
      <svg viewBox="0 0 1080 50" preserveAspectRatio="none" aria-hidden="true">
        <path d={audio.wave} stroke="#b1b2b9" strokeWidth="2" />
        <path
          d={audio.wave}
          stroke="var(--blue)"
          strokeWidth="2"
          style={{
            clipPath: "inset(0 " + (100 - (now / duration) * 100) + "% 0 0)",
          }}
        />
      </svg>
      {region && (
        <i
          aria-hidden="true"
          style={{
            left: (region.start / duration) * 100 + "%",
            width: ((region.end - region.start) / duration) * 100 + "%",
          }}
        />
      )}
      {draft && (
        <span className="loop-preview" aria-hidden="true">
          {time(draft.start, true)} – {time(draft.end, true)}
        </span>
      )}
      <b style={{ left: (now / duration) * 100 + "%" }} />
      <input
        type="range"
        min={0}
        max={duration}
        step="any"
        value={now}
        onChange={(e) => {
          if (!drag.current) audio.seek(+e.target.value);
        }}
        onPointerDown={(e) => {
          if (!e.isPrimary || e.button !== 0 || !audio.ready) return;
          e.preventDefault();
          setPointerFocus(true);
          const { left, width } = e.currentTarget.getBoundingClientRect();
          drag.current = {
            pointer: e.pointerId,
            x: e.clientX,
            left,
            width,
            start: position(e.clientX, left, width),
            moved: false,
          };
          e.currentTarget.focus();
          e.currentTarget.setPointerCapture(e.pointerId);
        }}
        onPointerMove={(e) => {
          const gesture = drag.current;
          if (!gesture || gesture.pointer !== e.pointerId) return;
          gesture.moved ||= Math.abs(e.clientX - gesture.x) >= 6;
          if (!gesture.moved) return;
          const end = position(e.clientX, gesture.left, gesture.width);
          preview({
            start: Math.min(gesture.start, end),
            end: Math.max(gesture.start, end),
          });
        }}
        onPointerUp={(e) => {
          const gesture = drag.current;
          if (!gesture || gesture.pointer !== e.pointerId) return;
          const end = position(e.clientX, gesture.left, gesture.width);
          const passage = {
            start: Math.min(gesture.start, end),
            end: Math.max(gesture.start, end),
          };
          const moved = gesture.moved || Math.abs(e.clientX - gesture.x) >= 6;
          cancel();
          e.currentTarget.releasePointerCapture(e.pointerId);
          if (!moved) audio.seek(end);
          else if (passage.end - passage.start >= Math.min(0.1, duration))
            onLoop(passage);
        }}
        onPointerCancel={cancel}
        onLostPointerCapture={cancel}
        onBlur={() => setPointerFocus(false)}
        onKeyDown={(e) => {
          setPointerFocus(false);
          if (e.key === "Escape" && drag.current) {
            e.preventDefault();
            cancel();
          }
        }}
        aria-label="Seek"
        aria-valuetext={time(now, true)}
        aria-describedby="wave-help"
      />
    </div>
  );
}
