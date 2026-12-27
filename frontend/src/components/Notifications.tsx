import { useEffect, useRef, useState } from "react";
import { Bell, Download, Globe, HardDrive, Images, Mountain, ScanFace, ShieldCheck, Upload, Circle, type LucideIcon } from "lucide-react";
import { isActive, safetyApi, versionThumbUrl, type ImportResult, type Job } from "../api";

const RUNNING_LABEL: Record<string, string> = {
  import: "Adding photos",
  edit: "Saving your edited photo",
  colorize: "Adding color with AI",
  ai_edit: "AI photo tool",
  backup: "Backing up",
  verify: "Checking photos for damage",
  export: "Exporting photos",
  rebuild_cache: "Preparing photos for viewing",
  find_faces: "Looking for faces",
  look_at_places: "Looking at places",
  share_setup: "Setting up the family website",
  share_publish: "Updating the family website",
  share_remove: "Taking the family website down",
  share_sync: "Bringing in changes from the family website",
  joined_copy: "Copying photos from a family album",
  joined_send: "Sending to a family album",
};

const ICON: Record<string, LucideIcon> = {
  import: Download,
  backup: HardDrive,
  verify: ShieldCheck,
  export: Upload,
  rebuild_cache: Images,
  find_faces: ScanFace,
  look_at_places: Mountain,
  share_setup: Globe,
  share_publish: Globe,
  share_remove: Globe,
  share_sync: Globe,
  joined_copy: Download,
  joined_send: Globe,
};

/** A sync that found nothing on the website (it runs every few minutes). */
const emptySync = (job: Job) =>
  job.type === "share_sync" && job.status === "done" && !job.result?.applied && !job.result?.added && !job.result?.versions && !job.result?.conflicts;

/** Housekeeping the app starts by itself: listed, but never counted as new or announced. */
export const isQuiet = (job: Job) =>
  (["rebuild_cache", "find_faces", "look_at_places"].includes(job.type) && job.status !== "failed") || emptySync(job);

export type Tone = "ok" | "warn" | "bad";

export interface OpenTarget {
  photoId: number;
  versionId?: number;
  trashed?: boolean;
}

export const photoName = (job: Job) => job.photo?.title || job.photo?.filename || "";

/** Where a notification leads: the photo, and the version the job made. */
export function targetOf(job: Job): OpenTarget | null {
  if (!job.photo_id) return null;
  const v = job.result?.version_id;
  return { photoId: job.photo_id, versionId: job.status === "done" && v ? v : undefined, trashed: job.photo?.trashed };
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

/** What a finished job says, and how it went. */
export function describe(job: Job): { text: string; tone: Tone } {
  const r = job.result;
  const s = job.status;
  const outcome = (done: string, stopped: string, failed: string): { text: string; tone: Tone } =>
    s === "done" ? { text: done, tone: "ok" }
      : s === "cancelled" ? { text: stopped, tone: "warn" }
        : { text: `${failed}: ${job.error ?? "unknown problem"}`, tone: "bad" };

  switch (job.type) {
    case "edit":
      return outcome("Edited version saved.",
        "Saving the edit was stopped. Nothing was changed.", "Saving the edit didn't work");
    case "colorize":
      return outcome("Color added.",
        "Adding color was stopped. Nothing was changed.", "Adding color didn't work");
    case "ai_edit": {
      const tool = job.task_title || "The AI tool";
      return outcome(`${tool} finished.`,
        `${tool} was stopped. Nothing was changed.`, `${tool} didn't work`);
    }
    case "backup":
      if (s === "done" && r?.failed) {
        return { text: `Backup finished, but ${plural(r.failed, "file", "files")} couldn't be copied.`, tone: "bad" };
      }
      return outcome("Backup complete. Your photos are safe on the backup drive.",
        "Backup stopped. Run it again to finish.", "The backup didn't finish");
    case "verify":
      if (s === "done") {
        if (!r?.problem_count) return { text: `All ${plural(r?.checked ?? 0, "original scan is", "original scans are")} undamaged.`, tone: "ok" };
        if (!r.unresolved) return { text: `${plural(r.repaired, "damaged scan was", "damaged scans were")} repaired from your backup.`, tone: "warn" };
        return { text: `${plural(r.unresolved, "photo has", "photos have")} damage that couldn't be repaired.`, tone: "bad" };
      }
      return outcome("", "Check stopped.", "The check didn't finish");
    case "export":
      if (s === "done") {
        return {
          text: `Exported ${plural(r?.exported ?? 0, "photo", "photos")}${r?.failed ? `; ${plural(r.failed, "photo", "photos")} couldn't be exported` : ""}.`,
          tone: r?.failed ? "warn" : "ok",
        };
      }
      return outcome("", "Export stopped.", "The export didn't finish");
    case "find_faces":
      if (s === "done") {
        const found = r?.faces ?? 0;
        return { text: found ? `Found ${plural(found, "face", "faces")} in ${plural(r?.photos ?? 0, "photo", "photos")}. See them under People.` : "Finished looking for faces.", tone: "ok" };
      }
      return outcome("", "Looking for faces was stopped. Start it again from People.", "Looking for faces didn't finish");
    case "look_at_places":
      if (s === "done") return { text: "Finished looking at places. See suggestions under Map, Places.", tone: "ok" };
      return outcome("", "Looking at places was stopped. Start it again from Map, Places.", "Looking at places didn't finish");
    case "share_setup":
      return outcome("The family website is ready. Open an album and choose Share online.",
        "Setting up the family website was stopped.", "Setting up the family website didn't work");
    case "share_publish":
      return outcome(
        r?.albums ? `The family website is up to date: ${plural(r.albums, "album", "albums")} online.` : "The family website is up to date. No albums are online.",
        "Updating the family website was stopped. It still shows the albums as they were.",
        "Updating the family website didn't work");
    case "share_remove":
      return outcome("The family website was taken down.", "Taking the website down was stopped.",
        "Taking the family website down didn't work");
    case "share_sync": {
      if (s !== "done") return outcome("", "Bringing in website changes was stopped.", "Bringing in changes from the website didn't work");
      const parts = [];
      if (r?.applied) parts.push(plural(r.applied, "change", "changes"));
      if (r?.added) parts.push(plural(r.added, "new photo", "new photos"));
      if (r?.versions) parts.push(plural(r.versions, "restored or colorized version", "restored or colorized versions"));
      const text = parts.length ? `From the family website: ${parts.join(", ")}.` : "Nothing new on the family website.";
      return r?.conflicts
        ? { text: `${text} ${plural(r.conflicts, "change needs", "changes need")} a choice: see Albums, Changes from the website.`, tone: "warn" }
        : { text, tone: "ok" };
    }
    case "joined_copy":
      if (s === "done") {
        return {
          text: `Copied ${plural(r?.copied ?? 0, "photo", "photos")} from the family album${r?.failed ? `; ${plural(r.failed, "photo", "photos")} couldn't be copied` : ""}.`,
          tone: r?.failed ? "warn" : "ok",
        };
      }
      return outcome("", "Copying from the family album was stopped.", "Copying from the family album didn't work");
    case "joined_send":
      return outcome(r?.version ? "Your version was sent to the family album." : "The photo was sent to the family album.",
        "Sending was stopped.", "Sending to the family album didn't work");
    case "rebuild_cache":
      return s === "failed"
        ? { text: "Some photos couldn't be prepared for viewing.", tone: "warn" }
        : { text: "All photos are ready to view.", tone: "ok" };
    default: // import
      if (s === "done") return { text: importSummary(r), tone: r?.failed ? "warn" : "ok" };
      if (s === "cancelled") {
        return { text: `Stopped. ${r ? `Added ${plural(r.imported, "photo", "photos")} before stopping.` : ""}`, tone: "warn" };
      }
      return { text: `Adding photos didn't finish: ${job.error ?? "unknown problem"}`, tone: "bad" };
  }
}

function timeAgo(iso: string | null): string {
  if (!iso) return "";
  const t = Date.parse(iso.endsWith("Z") ? iso : `${iso}Z`);
  if (Number.isNaN(t)) return "";
  const min = Math.round((Date.now() - t) / 60000);
  if (min < 1) return "Just now";
  if (min < 60) return `${min} min ago`;
  const h = Math.round(min / 60);
  if (h < 24) return `${h} ${h === 1 ? "hour" : "hours"} ago`;
  return new Date(t).toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

const SEEN_KEY = "notificationsSeen";

interface Props {
  jobs: Job[];
  onCancel: (id: number) => void;
  onDismiss: (ids: number[]) => void;
  onOpenPhoto: (target: OpenTarget) => void;
  onShowNewest: () => void;
  onOpenSafety: () => void;
}

/** A toolbar button with a count of new notifications; the list opens beneath it. */
export default function Notifications({ jobs, onCancel, onDismiss, onOpenPhoto, onShowNewest, onOpenSafety }: Props) {
  const [open, setOpen] = useState(false);
  const [seen, setSeen] = useState(() => Number(localStorage.getItem(SEEN_KEY) ?? 0));
  const [seenAtOpen, setSeenAtOpen] = useState(seen); // highlight what was new when the list opened
  const root = useRef<HTMLDivElement>(null);

  const running = jobs.filter(isActive).sort((a, b) => a.id - b.id);
  const finished = jobs.filter((j) => !isActive(j)).sort((a, b) => b.id - a.id);
  const unseen = finished.filter((j) => j.id > seen && !isQuiet(j));
  const worst: Tone | null = unseen.some((j) => describe(j).tone === "bad") ? "bad" : unseen.length ? "ok" : null;
  const progress = running.length ? Math.round((running.reduce((sum, j) => sum + j.progress, 0) / running.length) * 100) : 0;

  // Opening the list marks everything in it as seen.
  useEffect(() => {
    if (!open || !finished.length) return;
    const newest = finished[0].id;
    if (newest > seen) {
      setSeen(newest);
      localStorage.setItem(SEEN_KEY, String(newest));
    }
  }, [open, finished, seen]);

  // Close on a click elsewhere or Escape.
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (root.current && !root.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.stopImmediatePropagation();
        setOpen(false);
      }
    };
    window.addEventListener("mousedown", onDown);
    window.addEventListener("keydown", onKey, true);
    return () => {
      window.removeEventListener("mousedown", onDown);
      window.removeEventListener("keydown", onKey, true);
    };
  }, [open]);

  const go = (fn: () => void) => {
    setOpen(false);
    fn();
  };

  const label = running.length
    ? `Notifications: working, ${progress}% done`
    : unseen.length ? `Notifications: ${unseen.length} new` : "Notifications";

  return (
    <div className="notif" ref={root}>
      <button
        className={`btn icon notif-button${running.length ? " busy" : ""}`}
        aria-label={label}
        aria-expanded={open}
        aria-haspopup="dialog"
        title={label}
        onClick={() => {
          if (!open) setSeenAtOpen(seen);
          setOpen(!open);
        }}
      >
        {running.length ? (
          <>
            <span className="notif-ring" style={{ "--p": `${progress}%` } as React.CSSProperties} aria-hidden="true" />
            <span>{progress}%</span>
          </>
        ) : (
          <Bell size={20} aria-hidden="true" />
        )}
        {unseen.length > 0 && <span className={`notif-badge ${worst}`} aria-hidden="true">{unseen.length}</span>}
      </button>

      {open && (
        <div className="notif-panel" role="dialog" aria-label="Notifications">
          <div className="notif-head">
            <h2>Notifications</h2>
            {finished.length > 0 && (
              <button className="btn small" onClick={() => onDismiss(finished.map((j) => j.id))}>Clear All</button>
            )}
          </div>
          {running.length === 0 && finished.length === 0 && (
            <p className="notif-empty muted">Nothing new. When you add photos or use a tool, progress and results show up here.</p>
          )}
          <ul className="notif-list">
            {running.map((job) => (
              <li key={job.id} className="notif-item running">
                <Thumb job={job} />
                <div className="notif-text">
                  {photoName(job) && <strong>{photoName(job)}</strong>}
                  <span>
                    {job.status === "queued" ? "Waiting to start…" : job.cancel_requested ? "Stopping…" : RUNNING_LABEL[job.type] ?? "Working"}
                    {job.type === "ai_edit" && job.task_title ? `: ${job.task_title}` : ""}
                  </span>
                  {job.status === "running" && job.message && <span className="muted">{job.message}</span>}
                  <div className="progress" role="progressbar" aria-valuenow={Math.round(job.progress * 100)} aria-valuemin={0} aria-valuemax={100}>
                    <div className="progress-fill" style={{ width: `${Math.round(job.progress * 100)}%` }} />
                  </div>
                </div>
                <button className="btn small" disabled={job.cancel_requested} onClick={() => onCancel(job.id)}>Stop</button>
              </li>
            ))}
            {finished.map((job) => (
              <FinishedItem
                key={job.id}
                job={job}
                isNew={job.id > seenAtOpen && !isQuiet(job)}
                onDismiss={() => onDismiss([job.id])}
                onOpenPhoto={(t) => go(() => onOpenPhoto(t))}
                onShowNewest={() => go(onShowNewest)}
                onOpenSafety={() => go(onOpenSafety)}
              />
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

function Thumb({ job }: { job: Job }) {
  if (!job.photo_id) {
    const Icon = ICON[job.type] ?? Circle;
    return <span className="notif-thumb icon" aria-hidden="true"><Icon size={22} /></span>;
  }
  const v = job.status === "done" ? job.result?.version_id : undefined;
  const src = v ? versionThumbUrl(job.photo_id, v) : `/api/photos/${job.photo_id}/thumb`;
  return <img className="notif-thumb" src={src} alt="" loading="lazy" />; // a discarded version shows the photo
}

interface ItemProps {
  job: Job;
  isNew: boolean;
  onDismiss: () => void;
  onOpenPhoto: (t: OpenTarget) => void;
  onShowNewest: () => void;
  onOpenSafety: () => void;
}

function FinishedItem({ job, isNew, onDismiss, onOpenPhoto, onShowNewest, onOpenSafety }: ItemProps) {
  const [showFailures, setShowFailures] = useState(false);
  const { text, tone } = describe(job);
  const r = job.result;
  const target = targetOf(job);
  const failures = job.type === "import" ? r?.failures ?? [] : [];
  const name = photoName(job);

  return (
    <li className={`notif-item tone-${tone}${isNew ? " new" : ""}`}>
      {target ? (
        <button className="notif-thumb-link" onClick={() => onOpenPhoto(target)} tabIndex={-1} aria-hidden="true">
          <Thumb job={job} />
        </button>
      ) : <Thumb job={job} />}
      <div className="notif-text">
        {name && <strong>{name}{job.photo?.date ? <span className="muted">, {job.photo.date}</span> : null}</strong>}
        <span className={tone === "bad" ? "bad" : undefined}>{text}</span>
        <div className="notif-actions">
          <span className="notif-time muted">{timeAgo(job.finished_at)}</span>
          {target && (
            <button className="btn small" onClick={() => onOpenPhoto(target)}>
              {target.trashed ? "Show in Recently Deleted" : target.versionId ? "Open and Compare" : "Open Photo"}
            </button>
          )}
          {job.type === "import" && (r?.imported ?? 0) > 0 && (
            <button className="btn small" onClick={onShowNewest}>Show Them</button>
          )}
          {job.type === "export" && r?.folder && (r.exported ?? 0) > 0 && (
            <button className="btn small" onClick={() => void safetyApi.openFolder(r.folder).catch(() => undefined)}>Open Folder</button>
          )}
          {(job.type === "backup" || job.type === "verify") && tone !== "ok" && (
            <button className="btn small" onClick={onOpenSafety}>Open Backup & Safety</button>
          )}
          {failures.length > 0 && (
            <button className="btn link" onClick={() => setShowFailures((s) => !s)}>
              {showFailures ? "Hide details" : "Show which files"}
            </button>
          )}
        </div>
        {showFailures && (
          <ul className="failure-list">
            {failures.map((f) => (
              <li key={f.path}><code>{f.path}</code> — {f.error}</li>
            ))}
          </ul>
        )}
      </div>
      <button className="notif-dismiss" aria-label="Remove this notification" title="Remove" onClick={onDismiss}>×</button>
    </li>
  );
}
