import { useEffect, useId, useState } from "react";
import { safetyApi, type BackupInfo, type RestoreState } from "../api";
import { pickFolder } from "../native";

interface Props {
  suggestedParent: string;
  onDone: () => void;
  onClose: () => void;
}

function join(parent: string, child: string) {
  return parent.replace(/[\\/]+$/, "") + "\\" + child;
}

export default function RestoreDialog({ suggestedParent, onDone, onClose }: Props) {
  const titleId = useId();
  const [backup, setBackup] = useState<BackupInfo | null>(null);
  const [destination, setDestination] = useState("");
  const [state, setState] = useState<RestoreState | null>(null);
  const [error, setError] = useState<string | null>(null);
  const running = !!state?.running;

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && !running && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [running, onClose]);

  async function chooseBackup() {
    setError(null);
    const folder = await pickFolder();
    if (!folder) return;
    try {
      const info = await safetyApi.inspectBackup(folder);
      setBackup(info);
      setDestination(join(suggestedParent, "Family Archive (restored)"));
    } catch (e) {
      setBackup(null);
      setError((e as Error).message);
    }
  }

  async function chooseDestination() {
    const folder = await pickFolder();
    if (folder) setDestination(join(folder, "Family Archive (restored)"));
  }

  async function start() {
    if (!backup) return;
    setError(null);
    try {
      setState(await safetyApi.restore(backup.folder, destination));
      for (;;) {
        await new Promise((r) => setTimeout(r, 500));
        const s = await safetyApi.restoreStatus();
        setState(s);
        if (!s.running) {
          if (s.done) onDone();
          else setError(s.error ?? "The restore didn't finish.");
          return;
        }
      }
    } catch (e) {
      setState(null);
      setError((e as Error).message);
    }
  }

  const percent = Math.round((state?.progress ?? 0) * 100);

  return (
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && !running && onClose()}>
      <div className="modal" role="dialog" aria-modal="true" aria-labelledby={titleId}>
        <h2 id={titleId}>Restore from a Backup</h2>
        <p className="muted">
          Everything in the backup is copied into a new folder, checked, and then opened. The backup itself is not
          changed.
        </p>

        <span className="field">1. Find the backup</span>
        <p className="muted">Plug in the backup drive, then choose the drive or the “Family Photo Archive Backup” folder on it.</p>
        <button className="btn" disabled={running} onClick={chooseBackup}>Choose the Backup…</button>
        {backup && (
          <p className={`field-hint ${backup.complete ? "ok" : "warn"}`} role="status">
            Found a backup of {backup.photos?.toLocaleString() ?? "your"} photos
            {backup.last_backup_at && `, made ${new Date(backup.last_backup_at).toLocaleDateString()}`}.
            {!backup.complete && " The last backup didn't finish, so the newest photos may be missing."}
          </p>
        )}

        {backup && (
          <>
            <span className="field">2. Where should the restored archive go?</span>
            <div className="path-box">{destination}</div>
            <button className="btn small" disabled={running} onClick={chooseDestination}>Choose a Different Place…</button>
          </>
        )}

        {state?.running && (
          <div className="safety-progress" role="status">
            <div className="progress" role="progressbar" aria-valuenow={percent} aria-valuemin={0} aria-valuemax={100}>
              <div className="progress-fill" style={{ width: `${percent}%` }} />
            </div>
            <span className="muted">{state.message}</span>
          </div>
        )}
        {error && <p className="error">{error}</p>}

        <div className="actions end">
          <button className="btn" disabled={running} onClick={onClose}>Cancel</button>
          <button className="btn primary" disabled={!backup || !destination || running} onClick={start}>
            {running ? "Restoring…" : "Restore"}
          </button>
        </div>
      </div>
    </div>
  );
}

