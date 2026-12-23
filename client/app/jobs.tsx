import { ArrowRight, AudioLines, Check, CircleAlert } from "lucide-react";
import type { Job, JobSummary, useJobs } from "./api";
import { Loading } from "./components";
import { description, guidance } from "./job";

export const isActive = (job: Job) =>
  job.status === "queued" || job.status === "running";

export function JobList({ jobs }: { jobs: JobSummary[] }) {
  return (
    <ul className="jobs-list">
      {jobs.map((job) => {
        const active = isActive(job);
        const step = job.activity?.at(-1);
        const Icon = active
          ? AudioLines
          : job.status === "completed"
            ? Check
            : CircleAlert;
        return (
          <li key={job.id}>
            <a href={"#job/" + job.id} className="job-row">
              <span className={"job-marker" + (active ? " active" : "")}>
                <Icon size={20} />
              </span>
              <div className="job-row-info">
                <h3>{job.song_title}</h3>
                <p>
                  {active && job.cancel_requested
                    ? "Stopping at the next safe point"
                    : active && step
                      ? description(step)
                      : guidance[job.status]}
                </p>
                <time dateTime={job.created_at}>
                  {new Date(job.created_at).toLocaleString()}
                </time>
              </div>
              <span className="job-row-status">{job.status}</span>
              <ArrowRight size={19} aria-hidden="true" />
            </a>
          </li>
        );
      })}
    </ul>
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
  const active = jobs?.filter(isActive) ?? [];
  const history = jobs?.filter((job) => !isActive(job)) ?? [];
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
          <section aria-labelledby="active-jobs">
            <h2 id="active-jobs">In progress</h2>
            {active.length ? (
              <JobList jobs={active} />
            ) : (
              <div className="jobs-empty">
                <AudioLines size={28} />
                <p>No arrangements in progress.</p>
                <a href="#" className="outline-btn">
                  Open library <ArrowRight size={18} />
                </a>
              </div>
            )}
          </section>
          {history.length > 0 && (
            <section aria-labelledby="recent-jobs">
              <h2 id="recent-jobs">Past jobs</h2>
              <JobList jobs={history} />
            </section>
          )}
        </>
      )}
    </main>
  );
}
