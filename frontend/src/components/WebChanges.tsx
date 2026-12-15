import { useCallback, useEffect, useId, useState } from "react";
import { Globe, RefreshCw } from "lucide-react";
import { shareApi, thumbUrl, type WebConflict } from "../api";

interface Props {
  canSync: boolean; // this computer has the token
  syncing: boolean;
  onSync: () => void;
  onChanged: () => void; // a photo or the inbox changed
  onPublishing: (jobId: number) => void;
  onOpenPhoto: (photoId: number) => void;
  onClose: () => void;
}

function when(iso: string) {
  const t = Date.parse(iso);
  return Number.isNaN(t) ? "" : new Date(t).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
}

/** Changes editors made on the family website that the app didn't apply on
 * its own: the same detail had also been changed here since they looked, or
 * the app couldn't read what they wrote. */
export default function WebChanges({ canSync, syncing, onSync, onChanged, onPublishing, onOpenPhoto, onClose }: Props) {
  const titleId = useId();
  const [conflicts, setConflicts] = useState<WebConflict[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => shareApi.conflicts().then((r) => setConflicts(r.conflicts), (e: Error) => setError(e.message)), []);
  useEffect(() => {
    void load();
  }, [load, syncing]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  async function choose(c: WebConflict, use: "web" | "archive") {
    setError(null);
    try {
      const r = await shareApi.resolveConflict(c.id, use);
      setConflicts((list) => list?.filter((x) => x.id !== c.id) ?? null);
      if (r.job_id !== null) onPublishing(r.job_id);
      onChanged();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  return (
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal answers-dialog" role="dialog" aria-modal="true" aria-labelledby={titleId}>
        <div className="answers-head">
          <h2 id={titleId}>Changes from the website</h2>
          <span className="spacer" />
          <button className="btn" disabled={!canSync || syncing} onClick={onSync}
                  title={canSync ? "Bring in what editors changed on the website" : "Paste the Cloudflare token in Settings first"}>
            <RefreshCw size={16} aria-hidden="true" className={syncing ? "spin" : undefined} /> {syncing ? "Syncing…" : "Sync Now"}
          </button>
        </div>
        <p className="muted">
          Changes made by people who can edit an album go into the archive on their own, and you can undo them like any
          change. These few didn't: choose which version to keep.
        </p>
        {error && <p className="error" role="alert">{error}</p>}

        {conflicts === null ? (
          <p className="muted">Loading…</p>
        ) : conflicts.length === 0 ? (
          <div className="answers-empty">
            <Globe size={28} aria-hidden="true" />
            <p>Nothing to decide. Changes from the website that need a choice show up here.</p>
          </div>
        ) : (
          <ul className="answer-list">
            {conflicts.map((c) => (
              <li key={c.id} className="answer-card">
                {c.photo ? (
                  <button className="answer-thumb" title="Open the photo" onClick={() => onOpenPhoto(c.photo!.id)}>
                    <img src={thumbUrl(c.photo)} alt={c.photo.title || "The photo"} />
                  </button>
                ) : (
                  <div className="answer-thumb missing">{c.field === "upload" ? "Couldn't be opened" : "Photo no longer here"}</div>
                )}
                <div className="answer-body">
                  <p className="answer-from">
                    <strong>{c.from}</strong>
                    <span className="muted"> · {when(c.created_at)}{c.album ? ` · ${c.album.name}` : ""}</span>
                  </p>
                  {c.field === "upload" ? (
                    <>
                      <p>
                        added <strong>“{c.web}”</strong> on the website, but it couldn't be opened as a photo, so it
                        wasn't added. You could ask for it again, or for a JPEG copy.
                      </p>
                      <div className="actions">
                        <button className="btn small primary" onClick={() => void choose(c, "archive")}>OK</button>
                      </div>
                    </>
                  ) : (
                    <>
                      <p className="muted">
                        {c.reason === "unreadable"
                          ? `changed the ${c.label}, but the app can't read it as a date.`
                          : `changed the ${c.label}, but it was also changed here.`}
                      </p>
                      <dl className="answer-fields">
                        <div className="answer-field">
                          <dt>On the website</dt>
                          <dd>{c.web || <span className="muted">(blank)</span>}</dd>
                        </div>
                        <div className="answer-field">
                          <dt>In the archive</dt>
                          <dd>{c.archive || <span className="muted">(blank)</span>}</dd>
                        </div>
                      </dl>
                      <div className="actions">
                        {c.reason !== "unreadable" && (
                          <button className="btn small" onClick={() => void choose(c, "web")}>Use Website's</button>
                        )}
                        <button className="btn small primary" onClick={() => void choose(c, "archive")}>Keep Archive's</button>
                      </div>
                    </>
                  )}
                </div>
              </li>
            ))}
          </ul>
        )}
        <div className="actions end">
          <button className="btn" onClick={onClose}>Close</button>
        </div>
      </div>
    </div>
  );
}
