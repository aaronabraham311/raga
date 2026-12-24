import { useState } from "react";
import { ArrowRight, AudioLines, Check, CircleAlert } from "lucide-react";
import { time, type Job, type JobSummary, type useJobs } from "./api";
import { Loading } from "./components";
import { description, guidance } from "./job";

export const isActive = (job: Job) =>
  job.status === "queued" || job.status === "running";

const filters: { label: string; statuses: Job["status"][] }[] = [
  { label: "In progress", statuses: ["queued", "running"] },
  { label: "Completed", statuses: ["completed"] },
  { label: "Failed", statuses: ["failed"] },
  { label: "Interrupted", statuses: ["interrupted"] },
  { label: "Cancelled", statuses: ["cancelled"] },
];

export function SongJob({
  job,
  hasArrangement,
}: {
  job: JobSummary;
  hasArrangement: boolean;
}) {
  const active = isActive(job);
  const step = job.activity?.at(-1);
  const ready = job.status === "completed" && !!job.song_version_id;
  const Icon = active ? AudioLines : ready ? Check : CircleAlert;
  return (
    <section className="song-job" aria-label="Arrangement job">
      <Icon aria-hidden="true" />
      <div className="song-job-copy">
        <div className="song-job-heading">
          <h2>
            {active
              ? hasArrangement
                ? "Creating a new arrangement"
                : "Creating your first arrangement"
              : ready
                ? "Your new arrangement is ready"
                : guidance[job.status]}
          </h2>
          <span className="job-badge" data-status={job.status}>
            {job.status}
          </span>
        </div>
        <p role="status">
          {active && job.cancel_requested
            ? "Stopping at the next safe point"
            : active
              ? step
                ? description(step)
                : guidance[job.status]
              : ready
                ? "Open it when you’re ready to switch."
                : "View the job for details."}
        </p>
        {hasArrangement && <p>You can keep using this arrangement.</p>}
      </div>
      <a
        className={hasArrangement ? "outline-btn" : "primary"}
        href={
          ready
            ? "#song/" + job.song_id + "/" + job.song_version_id
            : "#job/" + job.id
        }
      >
        {ready ? "Open arrangement" : "View job"}
        <ArrowRight />
      </a>
    </section>
  );
}

export function JobsTable({
  jobs,
  empty = "No jobs yet. Start an arrangement from your library.",
}: {
  jobs: JobSummary[];
  empty?: string;
}) {
  return (
    <div
      className="jobs-table-scroll"
      role="region"
      aria-label="Jobs table"
      tabIndex={0}
    >
      <table className="jobs-table" aria-label="Jobs">
        <thead>
          <tr>
            <th scope="col">Song</th>
            <th scope="col">Status</th>
            <th scope="col">Progress</th>
            <th
              scope="col"
              className="job-metric"
              title="Recorded model cost in USD"
            >
              Cost
            </th>
            <th
              scope="col"
              className="job-metric"
              title="Recorded arrangement runtime"
            >
              Duration
            </th>
            <th scope="col">Submitted</th>
          </tr>
        </thead>
        <tbody>
          {jobs.map((job) => {
            const active = isActive(job);
            const step = job.activity?.at(-1);
            return (
              <tr key={job.id}>
                <th scope="row">
                  <a href={"#job/" + job.id}>{job.song_title}</a>
                </th>
                <td>
                  <span className="job-badge" data-status={job.status}>
                    {job.status}
                  </span>
                </td>
                <td>
                  {active && job.cancel_requested
                    ? "Stopping at the next safe point"
                    : active && step
                      ? description(step)
                      : guidance[job.status]}
                </td>
                <td className="job-metric">
                  {job.billing_status === "unknown"
                    ? "Unknown"
                    : job.cost_usd != null
                      ? "$" + job.cost_usd.toFixed(4)
                      : active
                        ? "Pending"
                        : "—"}
                </td>
                <td className="job-metric">
                  {active
                    ? "Pending"
                    : job.duration_seconds > 0 && job.duration_seconds < 1
                      ? "<1s"
                      : time(job.duration_seconds)}
                </td>
                <td>
                  <time dateTime={job.created_at}>
                    {new Date(job.created_at).toLocaleString()}
                  </time>
                </td>
              </tr>
            );
          })}
          {!jobs.length && (
            <tr>
              <td colSpan={6} className="jobs-table-empty">
                {empty}
              </td>
            </tr>
          )}
        </tbody>
      </table>
    </div>
  );
}

export function JobsError({ retry }: { retry: () => void }) {
  return (
    <div className="jobs-error" role="alert">
      <p>Job updates paused. Check that the local Studio server is running.</p>
      <button className="outline-btn" onClick={retry}>
        Refresh jobs
      </button>
    </div>
  );
}

export function JobsView({ request }: { request: ReturnType<typeof useJobs> }) {
  const jobs = request.data;
  const [selected, select] = useState<string[]>([]);
  const filtered =
    jobs?.filter(
      (job) =>
        !selected.length ||
        filters.some(
          (filter) =>
            selected.includes(filter.label) &&
            filter.statuses.includes(job.status),
        ),
    ) ?? [];
  return (
    <main className="jobs-page wrap">
      <div className="jobs-heading">
        <h1>Jobs</h1>
        <p>Follow your arrangements and pick up where you left off.</p>
      </div>
      {!jobs ? (
        <Loading {...request} />
      ) : (
        <>
          {request.error && <JobsError retry={request.retry} />}
          <fieldset className="job-filters">
            <legend>Status</legend>
            <div>
              <button
                type="button"
                aria-pressed={!selected.length}
                onClick={() => select([])}
              >
                All statuses
              </button>
              {filters.map((filter) => (
                <label key={filter.label}>
                  <input
                    type="checkbox"
                    checked={selected.includes(filter.label)}
                    onChange={(event) =>
                      select(
                        event.target.checked
                          ? [...selected, filter.label]
                          : selected.filter((value) => value !== filter.label),
                      )
                    }
                  />
                  {filter.label}
                </label>
              ))}
            </div>
          </fieldset>
          <JobsTable
            jobs={filtered}
            empty={
              selected.length ? "No jobs match these statuses." : undefined
            }
          />
        </>
      )}
    </main>
  );
}
