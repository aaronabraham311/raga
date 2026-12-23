import { useState } from "react";
import { cancel, deleteSong, type Song, type useJobs } from "./api";
import { Dialog } from "./components";
import { isActive, JobsError } from "./jobs";

export function DeleteSong({
  detail,
  jobs,
  canCancel,
  close,
  deleted,
}: {
  detail: Pick<Song, "id" | "title">;
  jobs: ReturnType<typeof useJobs>;
  canCancel: boolean;
  close: () => void;
  deleted: () => void;
}) {
  const [busy, working] = useState(false);
  const [stopping, stop] = useState<string>();
  const [error, fail] = useState("");
  const related = jobs.data?.filter((job) => job.song_id === detail.id) ?? [];
  const active = related.filter(isActive);
  const unresolved = related.filter(
    (job) =>
      job.billing_status === "unknown" || job.cleanup_confirmed === false,
  );
  const ready =
    jobs.data && !jobs.error && !active.length && !unresolved.length;
  return (
    <Dialog title="Delete song?" close={close} busy={busy}>
      <p>
        Permanently delete <strong>{detail.title}</strong>, its recording, all
        arrangement versions and associated jobs from this library? Files you
        downloaded separately remain. This cannot be undone.
      </p>
      {!jobs.data && !jobs.error && <p role="status">Checking jobs…</p>}
      {jobs.error && <JobsError retry={jobs.retry} />}
      {active.map((job) => {
        const waiting = job.cancel_requested || stopping === job.id;
        return (
          <div className="deletion-blocker" key={job.id}>
            <p role="status">
              {waiting
                ? "Stopping… Wait for the job to finish stopping, then delete the song."
                : "Cancel this job and wait for it to stop before deleting the song."}
            </p>
            <p>Work already in progress may still be charged.</p>
            <a href={"#job/" + job.id}>Review job</a>
            {canCancel ? (
              <button
                className="outline-btn"
                disabled={busy || waiting}
                onClick={async () => {
                  working(true);
                  fail("");
                  try {
                    await cancel(job.id);
                    stop(job.id);
                  } catch (error) {
                    fail(
                      error instanceof Error
                        ? error.message
                        : "Could not cancel the job.",
                    );
                  } finally {
                    working(false);
                    jobs.retry();
                  }
                }}
              >
                {waiting ? "Stopping…" : "Cancel job"}
              </button>
            ) : (
              <p>Start the generation worker to cancel this job.</p>
            )}
          </div>
        );
      })}
      {unresolved.map((job) => (
        <div className="deletion-blocker" key={job.id}>
          {job.billing_status === "unknown" && (
            <p>Resolve unknown job billing before deleting this song.</p>
          )}
          {job.cleanup_confirmed === false && (
            <p>Confirm remote sandbox cleanup before deleting this song.</p>
          )}
          <a href={"#job/" + job.id}>Review job</a>
        </div>
      ))}
      {error && <p role="alert">{error}</p>}
      <div className="deletion-actions">
        <button className="outline-btn" disabled={busy} onClick={close}>
          Keep song
        </button>
        <button
          className="primary danger"
          disabled={busy || !ready}
          onClick={async () => {
            working(true);
            fail("");
            try {
              await deleteSong(detail.id);
              jobs.retry();
              deleted();
            } catch (error) {
              fail(
                error instanceof Error
                  ? error.message
                  : "Could not delete the song.",
              );
              working(false);
              jobs.retry();
            }
          }}
        >
          {busy && !active.length ? "Deleting…" : "Delete song"}
        </button>
      </div>
    </Dialog>
  );
}
