import { useEffect, useId, useState } from "react";
import { aboutTime, type AiTask, type AiTools } from "../api";

interface Props {
  tools: AiTools | null;
  onStart: (task: AiTask) => Promise<void>;
  onOpenSettings: () => void;
  onClose: () => void;
}

const CHOICES: { task: AiTask; title: string; description: string }[] = [
  { task: "cleanup", title: "Clean Up Dust & Scratches",
    description: "Removes dust specks, spots and scratches. Leaves everything else alone." },
  { task: "restore", title: "Restore",
    description: "Repairs scratches, tears, creases and fading, and brings back detail. Keeps the photo's own colors or black and white." },
  { task: "restore_color", title: "Restore and Add Color",
    description: "Everything Restore does, plus realistic color." },
  { task: "enhance", title: "Enhance",
    description: "For photos in good shape: sharper and clearer, with less grain and better light." },
];

/** The big AI repair tools. Explains how to get them when they aren't set up. */
export default function AiToolsDialog({ tools, onStart, onOpenSettings, onClose }: Props) {
  const titleId = useId();
  const [task, setTask] = useState<AiTask>("restore");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && !busy && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [busy, onClose]);

  async function start() {
    setBusy(true);
    setError(null);
    try {
      await onStart(task);
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  }

  return (
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && !busy && onClose()}>
      <div className="modal colorize-dialog" role="dialog" aria-modal="true" aria-labelledby={titleId}>
        <h2 id={titleId}>Restore with AI</h2>
        {!tools?.available ? (
          <>
            <p>
              Restoring photos needs the free <strong>Photo Restoration</strong> AI pack. It's a large download
              (about 20 GB) that only has to happen once; after that everything runs on this computer.
            </p>
            <div className="actions end">
              <button className="btn" onClick={onClose}>Not Now</button>
              <button className="btn primary" onClick={onOpenSettings}>Open Settings…</button>
            </div>
          </>
        ) : (
          <>
            <p className="muted">
              These tools repaint the photo, so small details and faces can change a little. The result is saved
              as a separate version marked <em className="ai-badge">AI</em>; your original scan is never changed.
            </p>
            <div className="choice-list" role="radiogroup" aria-label="What should the AI do?">
              {CHOICES.map((c) => (
                <label key={c.task} className={`choice${c.task === task ? " selected" : ""}`}>
                  <input type="radio" name="ai-task" aria-label={c.title} aria-describedby={`${titleId}-${c.task}`}
                         checked={c.task === task} onChange={() => setTask(c.task)} />
                  <span>
                    <strong>{c.title}</strong>
                    <span className="muted" id={`${titleId}-${c.task}`}>{c.description}</span>
                  </span>
                </label>
              ))}
            </div>
            <p className="field-hint muted">
              Takes {tools.seconds ? aboutTime(tools.seconds) : "a minute or more"} on this computer, using {tools.model}.
              Nothing is sent over the internet.
            </p>
            {error && <p className="error" role="alert">{error}</p>}
            <div className="actions end">
              <button className="btn" disabled={busy} onClick={onClose}>Cancel</button>
              <button className="btn primary" disabled={busy} onClick={start}>
                {busy ? "Starting…" : CHOICES.find((c) => c.task === task)?.title}
              </button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
