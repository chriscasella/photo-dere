import { useEffect, useId, useState } from "react";
import { safetyApi } from "../api";
import { pickFolder } from "../native";

interface Props {
  photoIds: number[];
  onStarted: () => void;
  onClose: () => void;
}

export default function ExportDialog({ photoIds, onStarted, onClose }: Props) {
  const titleId = useId();
  const [folder, setFolder] = useState<string | null>(null);
  const [version, setVersion] = useState<"shown" | "original">("shown");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const n = photoIds.length;

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && !busy && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [busy, onClose]);

  async function choose() {
    const f = await pickFolder();
    if (f) setFolder(f);
  }

  async function start() {
    setBusy(true);
    setError(null);
    try {
      await safetyApi.exportPhotos(photoIds, folder, version);
      onStarted();
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  }

  return (
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && !busy && onClose()}>
      <div className="modal" role="dialog" aria-modal="true" aria-labelledby={titleId}>
        <h2 id={titleId}>Export {n.toLocaleString()} {n === 1 ? "Photo" : "Photos"}</h2>
        <p className="muted">
          Makes full-size copies that any computer, phone or photo website can open, named by date, title and people
          (like “1952-06 Lake house - Grandma and Joe.jpg”). Titles, stories, people and dates are stored inside each
          file. Good for sharing with relatives or printing.
        </p>

        <span className="field">Which version?</span>
        <div className="choice-list" role="radiogroup" aria-label="Which version">
          <label className={`choice${version === "shown" ? " selected" : ""}`}>
            <input type="radio" name="export-version" aria-label="The version shown in the album" checked={version === "shown"} onChange={() => setVersion("shown")} />
            <span>
              <strong>The version shown in the album</strong>
              <span className="muted">Includes your edits. AI-coloured versions are named and marked as AI.</span>
            </span>
          </label>
          <label className={`choice${version === "original" ? " selected" : ""}`}>
            <input type="radio" name="export-version" aria-label="The original scans" checked={version === "original"} onChange={() => setVersion("original")} />
            <span>
              <strong>The original scans</strong>
              <span className="muted">Exactly as they were scanned, with no edits.</span>
            </span>
          </label>
        </div>

        <span className="field">Where should they go?</span>
        {folder ? <div className="path-box">{folder}</div> : <p className="muted">The archive's Exports folder, unless you choose somewhere else (like a USB stick).</p>}
        <button className="btn small" disabled={busy} onClick={choose}>{folder ? "Choose a Different Folder…" : "Choose a Folder…"}</button>

        {error && <p className="error">{error}</p>}
        <div className="actions end">
          <button className="btn" disabled={busy} onClick={onClose}>Cancel</button>
          <button className="btn primary" disabled={busy} onClick={start}>
            {busy ? "Starting…" : `Export ${n.toLocaleString()} ${n === 1 ? "Photo" : "Photos"}`}
          </button>
        </div>
      </div>
    </div>
  );
}
