import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import {
  ArrowRight,
  AudioLines,
  Check,
  CircleAlert,
  CircleStop,
} from "lucide-react";
import { cancel, song, time, useLoad, watchJob, type Job } from "./api";
import { Cover } from "./cover";

type Step = NonNullable<Job["activity"]>[number];

export const guidance = {
  queued: "Waiting for the worker",
  running: "Checking the recording and model",
  failed: "Couldn’t finish the arrangement",
  interrupted: "Arrangement interrupted",
  cancelled: "Arrangement cancelled",
  completed: "Your arrangement is ready",
};

export function description(step: Step) {
  return {
    preparing: "Setting up the studio",
    arranging: "Planning the guitar part",
    executing: "Running the arranger’s code",
    extracting: "Preparing an audio excerpt",
    listening:
      step.clip_seconds == null
        ? "Reviewing an audio excerpt"
        : "Reviewing " +
          Number(step.clip_seconds.toPrecision(3)) +
          (step.clip_seconds === 1 ? " second" : " seconds") +
          " of audio",
    rendering: "Checking and rendering the guitar part",
    saving: "Saving your arrangement",
  }[step.stage];
}

function ElapsedTimer({
  start,
  end,
  label,
}: {
  start: string;
  end?: string;
  label: "Step" | "Total";
}) {
  const [now, tick] = useState(Date.now);
  useEffect(() => {
    if (end) return;
    const timer = setInterval(() => tick(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [end]);
  return (
    <span
      role="timer"
      aria-label={label === "Step" ? "Time on this step" : "Total job time"}
    >
      {label}{" "}
      {time(
        Math.max(0, (end ? Date.parse(end) : now) - Date.parse(start)) / 1000,
      )}
    </span>
  );
}

function Album({ id, spinning }: { id: string; spinning: boolean }) {
  const { data } = useLoad(
    useCallback((signal: AbortSignal) => song(id, signal), [id]),
  );
  return (
    <div className="job-album">
      <div className="job-art">
        <div className={"vinyl" + (spinning ? " spinning" : "")} />
        {data && <Cover song={data.title} />}
      </div>
      <h1>{data?.title}</h1>
      {data && <p>{time(data.duration_seconds)} · Guitar arrangement</p>}
    </div>
  );
}

export function JobView({ id, offline }: { id: string; offline?: boolean }) {
  const [job, update] = useState<Job>();
  const [error, fail] = useState("");
  const [stopping, stop] = useState(false);
  const [attempt, retry] = useState(0);
  useEffect(() => {
    if (!stopping) return watchJob(id, update, fail);
  }, [id, attempt, stopping]);
  const active = job?.status === "queued" || job?.status === "running";
  const cancelling = stopping || job?.cancel_requested;
  const live = active && !cancelling && !error;
  const [current, ...previous] = job?.activity?.slice().reverse() ?? [];
  const [narration, ...earlierNarration] =
    job?.narration?.slice().reverse() ?? [];
  const narrating =
    narration && current?.turn != null && narration.turn >= current.turn - 1;
  const entries = narration
    ? (active && narrating
        ? earlierNarration
        : [narration, ...earlierNarration]
      ).map((item) => ({
        at: item.created_at,
        turn: item.turn,
        text: item.text,
      }))
    : previous.map((item) => ({
        at: item.started_at,
        turn: item.turn,
        text: description(item),
      }));
  const headline =
    active && cancelling
      ? "Stopping at the next safe point"
      : active && error
        ? "Updates paused"
        : active && narrating
          ? narration.text
          : active && current
            ? description(current)
            : job && guidance[job.status];
  const history = useRef<HTMLOListElement>(null);
  const lastTop = useRef<number | undefined>(undefined);
  useLayoutEffect(() => {
    const list = history.current;
    const previousTop = lastTop.current;
    lastTop.current = list?.offsetTop;
    if (
      !list ||
      previousTop === undefined ||
      matchMedia("(prefers-reduced-motion: reduce)").matches
    )
      return;
    const delta = previousTop - list.offsetTop;
    if (!delta) return;
    const motion = list.animate(
      [{ transform: `translateY(${delta}px)` }, { transform: "translateY(0)" }],
      {
        duration: 420,
        easing: getComputedStyle(list).getPropertyValue("--step-ease"),
      },
    );
    return () => motion.cancel();
  }, [headline, live]);

  const Icon = active
    ? AudioLines
    : job?.status === "completed"
      ? Check
      : CircleAlert;
  return (
    <main className="job-view wrap">
      {job && (
        <Album id={job.song_id} spinning={live && job.status === "running"} />
      )}
      <section>
        {!job && !error && <p role="status">Checking job…</p>}
        {job && (
          <>
            <div className="job-status">
              <Icon size={19} />
              <span aria-live="polite">{job.status}</span>
              {offline && <span>Offline demo</span>}
              {live && current?.turn && <span>Pass {current.turn}</span>}
            </div>
            <div className="job-timers">
              {active && current?.started_at && (
                <ElapsedTimer start={current.started_at} label="Step" />
              )}
              {(active || job.finished_at) && (
                <ElapsedTimer
                  start={job.created_at}
                  end={job.finished_at ?? undefined}
                  label="Total"
                />
              )}
            </div>
            <div className={"job-summary" + (narration ? " narrated" : "")}>
              <h2 aria-live="polite" aria-atomic="true">
                <span key={headline}>{headline}</span>
              </h2>
              {(live || narration) && (
                <ol
                  ref={history}
                  className="job-history"
                  aria-label="Recent activity"
                >
                  {entries.map((step) => (
                    <li key={step.at}>
                      <div>
                        <span>{step.text}</span>
                        <small>
                          {step.turn ? "Pass " + step.turn : "Setup"}
                        </small>
                      </div>
                    </li>
                  ))}
                </ol>
              )}
              {offline && cancelling ? (
                <p>
                  {active
                    ? "Waiting for the current demo step to finish."
                    : "Your saved arrangements are still available."}
                </p>
              ) : (
                job.message && <p>{job.message}</p>
              )}
              {!offline && job.status === "cancelled" && (
                <p>In-flight requests may still incur charges.</p>
              )}
              {job.billing_status === "unknown" && (
                <p role="alert">
                  Model billing is unresolved. Further generation is paused
                  until the charge is verified.
                </p>
              )}
              {job.cleanup_confirmed === false && (
                <p role="alert">
                  Sandbox cleanup was not confirmed. Check the local run record.
                </p>
              )}
              {job.cost_usd != null && (
                <p>
                  {offline
                    ? "Offline demo · No charges"
                    : "Recorded model cost $" + job.cost_usd.toFixed(4)}
                </p>
              )}
            </div>
            <div className="job-actions">
              <a
                className={job.song_version_id ? "primary" : "outline-btn"}
                href={
                  "#song/" +
                  job.song_id +
                  (job.song_version_id ? "/" + job.song_version_id : "")
                }
              >
                {job.song_version_id ? "Open arrangement" : "Return to song"}{" "}
                <ArrowRight />
              </a>
              {active && (
                <button
                  className="outline-btn"
                  disabled={cancelling}
                  onClick={async () => {
                    stop(true);
                    fail("");
                    try {
                      update(await cancel(id));
                    } catch {
                      fail(
                        "Could not confirm cancellation. Check the job status.",
                      );
                    } finally {
                      stop(false);
                    }
                  }}
                >
                  <CircleStop />
                  {cancelling ? "Stopping…" : "Cancel job"}
                </button>
              )}
            </div>
          </>
        )}
        {error && (
          <>
            <p role="alert">{error}</p>
            <button
              className="outline-btn"
              onClick={() => {
                fail("");
                retry((v) => v + 1);
              }}
            >
              Check status again
            </button>
          </>
        )}
      </section>
    </main>
  );
}
