import { useState } from "react";
import { safetyApi, type ImportResult, type Job } from "../api";

const RUNNING_LABEL: Record<string, string> = {
  import: "Adding photos",
  edit: "Saving your edited photo",
  colorize: "Adding color with AI",
  ai_edit: "AI photo tool",
  backup: "Backing up",
  verify: "Checking photos for damage",
  export: "Exporting photos",
  rebuild_cache: "Preparing photos for viewing",
};

interface Props {
  jobs: Job[];
  onCancel: (id: number) => void;
  onDismiss: (id: number) => void;
}

export default function JobPanel({ jobs, onCancel, onDismiss }: Props) {
  if (jobs.length === 0) return null;
  // Oldest first reads naturally: what's running now, then what's waiting.
  const ordered = [...jobs].sort((a, b) => a.id - b.id);
  return (
    <div className="job-panel">
      {ordered.map((job) => (
        <JobRow key={job.id} job={job} onCancel={onCancel} onDismiss={onDismiss} />
      ))}
    </div>
  );
}

function plural(n: number, one: string, many: string) {
  return `${n.toLocaleString()} ${n === 1 ? one : many}`;
}

function importSummary(r: ImportResult | null): string {
  if (!r) return "";
  if (r.found === 0) return "No photos were found in what you chose.";
  const parts = [`Added ${plural(r.imported, "photo", "photos")}.`];
  if (r.duplicates) {
    parts.push(`${r.duplicates.toLocaleString()} ${r.duplicates === 1 ? "was" : "were"} already in your archive.`);
  }
  if (r.failed) parts.push(`${plural(r.failed, "file", "files")} couldn't be added.`);
  return parts.join(" ");
}

function JobRow({ job, onCancel, onDismiss }: { job: Job; onCancel: (id: number) => void; onDismiss: (id: number) => void }) {
  const [showFailures, setShowFailures] = useState(false);
  const r = job.result;
  const percent = Math.round(job.progress * 100);

  if (job.status === "queued" || job.status === "running") {
    return (
      <div className="job-row">
        <div className="job-text">
          <strong>{job.status === "queued" ? "Waiting to start…" : job.cancel_requested ? "Stopping…" : RUNNING_LABEL[job.type] ?? "Working"}</strong>
          <span className="muted">{job.status === "running" ? job.message : ""}</span>
        </div>
        <div className="progress" role="progressbar" aria-valuenow={percent} aria-valuemin={0} aria-valuemax={100}>
          <div className="progress-fill" style={{ width: `${percent}%` }} />
        </div>
        <button className="btn small" disabled={job.cancel_requested} onClick={() => onCancel(job.id)}>
          Stop
        </button>
      </div>
    );
  }

  const failures = job.type === "import" ? r?.failures ?? [] : [];
  let text: string;
  let tone = "ok";
  if (job.type === "edit") {
    text = job.status === "done"
      ? "Your edited photo was saved as a new version. The original is unchanged."
      : job.status === "cancelled"
        ? "Saving the edit was stopped. Nothing was changed."
        : `Saving the edited photo didn't work: ${job.error ?? "unknown problem"}`;
    tone = job.status === "done" ? "ok" : job.status === "cancelled" ? "warn" : "bad";
  } else if (job.type === "colorize") {
    text = job.status === "done"
      ? "An AI-colored version was added. Open the photo to compare it with the original."
      : job.status === "cancelled"
        ? "Colorizing was stopped. Nothing was changed."
        : `Adding color didn't work: ${job.error ?? "unknown problem"}`;
    tone = job.status === "done" ? "ok" : job.status === "cancelled" ? "warn" : "bad";
  } else if (job.type === "ai_edit") {
    text = job.status === "done"
      ? "The AI tool finished. Open the photo to compare the new version with the one it came from."
      : job.status === "cancelled"
        ? "The AI tool was stopped. Nothing was changed."
        : `The AI tool didn't work: ${job.error ?? "unknown problem"}`;
    tone = job.status === "done" ? "ok" : job.status === "cancelled" ? "warn" : "bad";
  } else if (job.type === "backup") {
    text = job.status === "done"
      ? r?.failed
        ? `Backup finished, but ${plural(r.failed, "file", "files")} couldn't be copied. Open Backup & Safety for details.`
        : "Backup complete. Your photos are safe on the backup drive."
      : job.status === "cancelled"
        ? "Backup stopped. Run it again to finish."
        : `The backup didn't finish: ${job.error ?? "unknown problem"}`;
    tone = job.status === "done" && !r?.failed ? "ok" : job.status === "cancelled" ? "warn" : "bad";
  } else if (job.type === "verify") {
    text = job.status === "done"
      ? !r?.problem_count
        ? `All ${plural(r?.checked ?? 0, "original scan is", "original scans are")} undamaged.`
        : !r.unresolved
          ? `${plural(r.repaired, "damaged scan was", "damaged scans were")} repaired from your backup.`
          : `${plural(r.unresolved, "photo has", "photos have")} damage that couldn't be repaired. Open Backup & Safety for details.`
      : job.status === "cancelled"
        ? "Check stopped."
        : `The check didn't finish: ${job.error ?? "unknown problem"}`;
    tone = job.status === "done" && !r?.unresolved ? (r?.problem_count ? "warn" : "ok") : job.status === "cancelled" ? "warn" : "bad";
  } else if (job.type === "export") {
    text = job.status === "done"
      ? `Exported ${plural(r?.exported ?? 0, "photo", "photos")}${r?.failed ? `; ${plural(r.failed, "photo", "photos")} couldn't be exported` : ""}.`
      : job.status === "cancelled"
        ? `Export stopped.`
        : `The export didn't finish: ${job.error ?? "unknown problem"}`;
    tone = job.status === "done" && !r?.failed ? "ok" : job.status === "cancelled" ? "warn" : "bad";
  } else if (job.type === "rebuild_cache") {
    text = job.status === "failed" ? "Some photos couldn't be prepared for viewing." : "All photos are ready to view.";
    tone = job.status === "failed" ? "warn" : "ok";
  } else if (job.status === "done") {
    text = importSummary(r);
    if (r?.failed) tone = "warn";
  } else if (job.status === "cancelled") {
    text = `Stopped. ${r ? `Added ${plural(r.imported, "photo", "photos")} before stopping.` : ""}`;
    tone = "warn";
  } else {
    text = `Adding photos didn't finish: ${job.error ?? "unknown problem"}`;
    tone = "bad";
  }

  return (
    <div className={`job-row done ${tone}`}>
      <div className="job-text">
        <strong>{text}</strong>
        {failures.length > 0 && (
          <button className="btn link" onClick={() => setShowFailures((s) => !s)}>
            {showFailures ? "Hide details" : "Show which files"}
          </button>
        )}
        {showFailures && (
          <ul className="failure-list">
            {failures.map((f) => (
              <li key={f.path}>
                <code>{f.path}</code> — {f.error}
              </li>
            ))}
          </ul>
        )}
      </div>
      {job.type === "export" && r?.folder && (r.exported ?? 0) > 0 && (
        <button className="btn small" onClick={() => void safetyApi.openFolder(r.folder).catch(() => undefined)}>
          Open Folder
        </button>
      )}
      <button className="btn small" onClick={() => onDismiss(job.id)}>OK</button>
    </div>
  );
}
