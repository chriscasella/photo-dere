import { useCallback, useEffect, useId, useState } from "react";
import {
  BACKUP_REMINDER_DAYS,
  daysAgo,
  safetyApi,
  waitForJob,
  type BackupStatus,
  type Job,
  type VerifyProblem,
} from "../api";
import { pickFolder } from "../native";

interface Props {
  onClose: () => void;
  onRestore: () => void;
  onChanged: () => void;
}

type Running = { kind: "backup" | "verify"; job: Job | null } | null;

export default function BackupDialog({ onClose, onRestore, onChanged }: Props) {
  const titleId = useId();
  const [status, setStatus] = useState<BackupStatus | null>(null);
  const [running, setRunning] = useState<Running>(null);
  const [result, setResult] = useState<{ tone: "ok" | "warn" | "bad"; text: string } | null>(null);
  const [problems, setProblems] = useState<VerifyProblem[]>([]);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(() => safetyApi.status().then(setStatus, (e: Error) => setError(e.message)), []);
  useEffect(() => void refresh(), [refresh]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  async function backUp(location?: string) {
    setError(null);
    setResult(null);
    try {
      const { job_id } = await safetyApi.backup(location);
      setRunning({ kind: "backup", job: null });
      const job = await waitForJob(job_id, (j) => setRunning({ kind: "backup", job: j }));
      const r = job.result;
      if (job.status === "done" && r && !r.failed) {
        setResult({
          tone: "ok",
          text: r.copied
            ? `Backup complete. ${r.copied.toLocaleString()} new or changed ${r.copied === 1 ? "file was" : "files were"} copied.`
            : "Backup complete. Everything was already backed up.",
        });
      } else if (job.status === "done") {
        setResult({ tone: "bad", text: `${r?.failed} ${r?.failed === 1 ? "file" : "files"} couldn't be backed up. Run “Check Photos for Damage” to find out more.` });
      } else if (job.status === "cancelled") {
        setResult({ tone: "warn", text: "Backup stopped. What was copied so far is kept; run it again to finish." });
      } else {
        setResult({ tone: "bad", text: job.error ?? "The backup didn't finish." });
      }
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setRunning(null);
      await refresh();
      onChanged();
    }
  }

  async function chooseLocation() {
    const folder = await pickFolder();
    if (folder) await backUp(folder);
  }

  async function verify() {
    setError(null);
    setResult(null);
    setProblems([]);
    try {
      const { job_id } = await safetyApi.verify();
      setRunning({ kind: "verify", job: null });
      const job = await waitForJob(job_id, (j) => setRunning({ kind: "verify", job: j }));
      const r = job.result;
      if (job.status === "done" && r) {
        setProblems(r.problems ?? []);
        if (!r.problem_count && r.db_ok) {
          setResult({ tone: "ok", text: `All ${r.checked.toLocaleString()} original scans are exactly as they were imported.` });
        } else if (!r.unresolved && r.db_ok) {
          setResult({ tone: "warn", text: `${r.repaired} damaged or missing ${r.repaired === 1 ? "scan was" : "scans were"} found and repaired from your backup.` });
        } else {
          setResult({
            tone: "bad",
            text: r.db_ok
              ? `${r.unresolved} ${r.unresolved === 1 ? "photo has a problem" : "photos have problems"} that couldn't be repaired${status?.location ? "" : " (there's no backup to repair from)"}.`
              : "The photo catalogue itself is damaged. Restore it from your backup.",
          });
        }
      } else if (job.status === "cancelled") {
        setResult({ tone: "warn", text: "Check stopped before the end." });
      } else {
        setResult({ tone: "bad", text: job.error ?? "The check didn't finish." });
      }
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setRunning(null);
      await refresh();
    }
  }

  const overdue = status && status.photos > 0 && (status.days_since === null || status.days_since >= BACKUP_REMINDER_DAYS);
  const percent = Math.round((running?.job?.progress ?? 0) * 100);

  return (
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal safety-dialog" role="dialog" aria-modal="true" aria-labelledby={titleId}>
        <h2 id={titleId}>Backup &amp; Safety</h2>

        <section className="safety-section">
          <h3>Backup</h3>
          {!status ? (
            <p className="muted">Loading…</p>
          ) : status.location ? (
            <>
              <p className={overdue ? "warning" : ""}>
                Last backup: <strong>{daysAgo(status.days_since)}</strong>
                {status.last_summary?.photos != null && status.days_since !== null &&
                  ` (${status.last_summary.photos.toLocaleString()} photos)`}
              </p>
              <p className="muted">
                Kept in <code>{status.location}</code>
                {!status.available && <span className="bad"> (not connected right now)</span>}
              </p>
              {status.same_drive && (
                <p className="field-hint warn" role="note">
                  This backup is on the same drive as your archive. If that drive fails, both are lost. An external
                  drive is much safer.
                </p>
              )}
            </>
          ) : (
            <p>
              Your photos aren't backed up yet. Plug in an external drive or USB stick and choose it below. Each backup
              after the first only copies what's new.
            </p>
          )}
          <div className="actions">
            {status?.location && (
              <button className="btn primary" disabled={!!running || !status.available} onClick={() => backUp()}>
                Back Up Now
              </button>
            )}
            <button className={`btn${status?.location ? "" : " primary"}`} disabled={!!running} onClick={chooseLocation}>
              {status?.location ? "Back Up Somewhere Else…" : "Choose Where to Back Up…"}
            </button>
          </div>
        </section>

        <section className="safety-section">
          <h3>Check Photos for Damage</h3>
          <p className="muted">
            Reads every original scan and confirms it's exactly as it was imported. Damaged or missing scans are repaired
            from your backup automatically. This can take a while for a large archive.
            {status?.last_verify && ` Last checked ${new Date(status.last_verify.checked_at).toLocaleDateString()}.`}
          </p>
          <div className="actions">
            <button className="btn" disabled={!!running} onClick={verify}>Check Photos for Damage</button>
          </div>
        </section>

        {running && (
          <div className="safety-progress" role="status">
            <div className="progress" role="progressbar" aria-valuenow={percent} aria-valuemin={0} aria-valuemax={100}>
              <div className="progress-fill" style={{ width: `${percent}%` }} />
            </div>
            <span className="muted">{running.job?.message || (running.kind === "backup" ? "Starting the backup…" : "Starting the check…")}</span>
          </div>
        )}
        {result && <p className={`field-hint ${result.tone}`} role="status">{result.text}</p>}
        {problems.length > 0 && (
          <ul className="failure-list">
            {problems.map((p, i) => (
              <li key={i}>
                {p.filename}: {p.problem === "changed" ? "damaged" : p.problem}
                {p.repaired ? " (repaired from backup)" : ""}
              </li>
            ))}
          </ul>
        )}
        {error && <p className="error">{error}</p>}

        <section className="safety-section">
          <h3>Restore</h3>
          <p className="muted">Lost your archive, or setting up a new computer? Bring everything back from a backup.</p>
          <div className="actions">
            <button className="btn" disabled={!!running} onClick={onRestore}>Restore from a Backup…</button>
          </div>
        </section>

        <div className="actions end">
          {running && <span className="muted">You can close this; it keeps going in the background.</span>}
          <button className="btn" onClick={onClose}>Close</button>
        </div>
      </div>
    </div>
  );
}
