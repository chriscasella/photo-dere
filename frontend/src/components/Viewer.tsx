import { useCallback, useEffect, useRef, useState } from "react";
import {
  NO_EDITS,
  renderUrl,
  sameEdits,
  aiApi,
  type AiStatus,
  type AiTask,
  type ColorizeMode,
  versionApi,
  versionPreviewUrl,
  versionThumbUrl,
  waitForJob,
  type Facets,
  type LastChange,
  type PhotoDetail,
  type PhotoSummary,
  type Version,
} from "../api";
import AiToolsDialog from "./AiToolsDialog";
import ColorizeDialog from "./ColorizeDialog";
import CompareView from "./CompareView";
import DetailsPanel from "./DetailsPanel";
import Editor from "./Editor";

interface Props {
  photos: PhotoSummary[];
  index: number;
  facets: Facets | null;
  reloadKey: number;
  lastChange: LastChange | null;
  onIndexChange: (index: number) => void;
  onClose: () => void;
  onSaved: (detail: PhotoDetail) => void;
  onUndo: () => void;
  onVersionsChanged: () => void;
  onDelete: (photoId: number) => void;
  onOpenSettings: () => void;
  aiVersion: number; // changes when AI tools were installed or changed in Settings
  openVersion?: { photoId: number; versionId: number } | null; // show and compare this version (from a notification)
}

const isTyping = (target: EventTarget | null) =>
  target instanceof HTMLElement &&
  (target.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName));

const ratio = (v: Version | undefined) => (v?.width && v?.height ? v.width / v.height : 0);

/** What to compare a version with. The slider only makes sense when both
 *  pictures line up exactly, so for an edit that turned, straightened or
 *  cropped the photo, "before" is drawn with that same framing (and only the
 *  color and brightness changes differ). An edit that only changed the
 *  framing is shown side by side with the untouched photo instead. */
function compareSources(photoId: number, current: Version | undefined, before: Version | undefined) {
  const plain = { beforeSrc: versionPreviewUrl(photoId, before?.id ?? 0), slider: false };
  if (!current) return plain;
  const p = current.kind === "edit" ? current.params : null;
  if (p) {
    const framingOnly = { ...p, exposure: 0, brightness: 0, contrast: 0, auto_levels: false };
    const reframed = p.rotate !== 0 || p.straighten !== 0 || p.crop !== null;
    if (reframed) {
      return sameEdits(framingOnly, p)
        ? plain
        : { beforeSrc: renderUrl(photoId, current.base ?? 0, framingOnly, true, 2048), slider: true };
    }
  }
  return { ...plain, slider: Math.abs(ratio(current) - ratio(before)) < 0.005 };
}

export default function Viewer(props: Props) {
  const { photos, index, onIndexChange, onClose, onVersionsChanged } = props;
  const photo = photos[index];
  const hasPrev = index > 0;
  const hasNext = index < photos.length - 1;
  const [showDetails, setShowDetails] = useState(() => localStorage.getItem("showDetails") !== "0");
  const [versions, setVersions] = useState<Version[]>([]);
  const [viewing, setViewing] = useState<number | null>(null);
  const [comparing, setComparing] = useState(false);
  const [editing, setEditing] = useState<{ base: number; initial: Version["params"] } | null>(null);
  const [saving, setSaving] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [ai, setAi] = useState<AiStatus | null>(null);
  const [colorizing, setColorizing] = useState<{ base: number; model?: string; strength?: number } | null>(null);
  const [aiToolsOpen, setAiToolsOpen] = useState(false);

  useEffect(() => {
    aiApi.status().then(setAi, () => setAi(null));
  }, [props.aiVersion]);

  useEffect(() => localStorage.setItem("showDetails", showDetails ? "1" : "0"), [showDetails]);

  const loadSeq = useRef(0);
  const loadVersions = useCallback(
    async (select?: number) => {
      const seq = ++loadSeq.current;
      const { versions } = await versionApi.list(photo.id);
      if (seq !== loadSeq.current) return; // a newer request (e.g. from a notification) wins
      setVersions(versions);
      setViewing(select ?? versions.find((v) => v.shown)?.id ?? 0);
    },
    [photo.id],
  );

  useEffect(() => {
    setVersions([]);
    setViewing(null);
    setComparing(false);
    setMessage(null);
    loadVersions().catch(() => setViewing(0));
  }, [loadVersions]);

  // Opened from a notification: show the version the job made, beside the one it came from.
  const handledOpen = useRef<Props["openVersion"]>(null);
  const openVersion = props.openVersion;
  useEffect(() => {
    if (!openVersion || openVersion === handledOpen.current || openVersion.photoId !== photo.id) return;
    handledOpen.current = openVersion;
    loadVersions(openVersion.versionId).then(() => setComparing(true), () => undefined);
  }, [openVersion, photo.id, loadVersions]);

  const current = versions.find((v) => v.id === viewing);
  // Each version is compared with what it was made from (usually the original scan).
  const before = versions.find((v) => v.id === (current?.base ?? 0)) ?? versions.find((v) => v.id === 0);
  const beforeLabel = before && before.id !== 0 ? `Before (${before.label})` : "Original scan";
  const comparison = compareSources(photo.id, current, before);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (editing || saving || colorizing || aiToolsOpen) return; // the editor and dialogs handle their own keys
      if (e.key === "Escape") {
        if (isTyping(e.target)) (e.target as HTMLElement).blur();
        else if (comparing) setComparing(false);
        else onClose();
        return;
      }
      if (isTyping(e.target)) return;
      if (e.key === "ArrowLeft" && hasPrev) onIndexChange(index - 1);
      else if (e.key === "ArrowRight" && hasNext) onIndexChange(index + 1);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [index, hasPrev, hasNext, onIndexChange, onClose, editing, saving, comparing, colorizing, aiToolsOpen]);

  // Warm the cache for the neighbours so paging feels instant.
  useEffect(() => {
    for (const n of [photos[index - 1], photos[index + 1]]) {
      if (n) new Image().src = `/api/photos/${n.id}/preview?v=${n.v}`;
    }
  }, [photos, index]);

  function startEditing() {
    if (!current) return;
    // Refining an earlier edit starts from its settings on the same base, so
    // the photo is only ever processed once from the best source.
    if (current.kind === "edit" && current.params) {
      setEditing({ base: current.base ?? 0, initial: current.params });
    } else {
      setEditing({ base: current.id, initial: NO_EDITS });
    }
  }

  async function saveEdit(params: NonNullable<Version["params"]>) {
    if (!editing) return;
    const { job_id } = await versionApi.saveEdit(photo.id, editing.base, params);
    setEditing(null);
    setSaving("Saving your edited photo…");
    try {
      const job = await waitForJob(job_id, (j) => j.message && setSaving(j.message));
      if (job.status === "done" && job.result?.version_id) {
        await loadVersions(job.result.version_id);
        setMessage("Saved as a new version and shown in the album. Your original scan is unchanged.");
        onVersionsChanged();
      } else {
        setMessage(`The edit couldn't be saved: ${job.error ?? "unknown problem"}`);
      }
    } finally {
      setSaving(null);
    }
  }

  function startColorizing() {
    if (!current) return;
    // Trying another style starts again from the same photo, never from AI colors.
    if (current.kind === "colorize") {
      setColorizing({ base: current.base ?? 0, model: current.params?.model, strength: current.params?.strength });
    } else {
      setColorizing({ base: current.id });
    }
  }

  async function runColorize(model: string, strength: number) {
    if (!colorizing) return;
    const { job_id } = await aiApi.colorize(photo.id, colorizing.base, model, strength);
    setColorizing(null);
    setMessage(null);
    setSaving("Adding color…");
    try {
      const job = await waitForJob(job_id, (j) => j.message && setSaving(j.message));
      if (job.status === "done" && job.result?.version_id) {
        await loadVersions(job.result.version_id);
        setComparing(true);
        setMessage(
          "Here's the AI-colored version beside the photo it was made from. If you like it, choose “Show This Version in the Album”.",
        );
      } else if (job.status === "cancelled") {
        setMessage("Colorizing was stopped.");
      } else {
        setMessage(`The color couldn't be added: ${job.error ?? "unknown problem"}`);
      }
    } finally {
      setSaving(null);
    }
  }

  /** Run one of the big AI tools and show the result beside what it came from. */
  async function runAiTool(base: number, task: AiTask, mode?: ColorizeMode) {
    const { job_id } = await aiApi.edit(photo.id, base, task, mode);
    setColorizing(null);
    setAiToolsOpen(false);
    setMessage(null);
    setSaving("Starting the AI…");
    try {
      const job = await waitForJob(job_id, (j) => j.message && setSaving(j.message));
      if (job.status === "done" && job.result?.version_id) {
        await loadVersions(job.result.version_id);
        setComparing(true);
        setMessage("Here's the AI version beside the photo it was made from. If you like it, choose “Show This Version in the Album”.");
        onVersionsChanged();
      } else if (job.status === "cancelled") {
        setMessage("The AI tool was stopped.");
      } else {
        setMessage(`The AI tool didn't work: ${job.error ?? "unknown problem"}`);
      }
    } finally {
      setSaving(null);
    }
  }

  // AI tools start from the photo itself, never from another AI result.
  const aiBase = current ? (current.is_ai ? current.base ?? 0 : current.id) : 0;

  async function showInAlbum(id: number) {
    const { versions } = await versionApi.show(photo.id, id);
    setVersions(versions);
    setMessage(id === 0 ? "The original scan is now shown in the album." : "This version is now shown in the album.");
    onVersionsChanged();
  }

  async function removeVersion(v: Version) {
    if (!window.confirm(`Remove the “${v.label}” version? The original scan is not affected.`)) return;
    const { versions } = await versionApi.remove(photo.id, v.id);
    setVersions(versions);
    setViewing(versions.find((x) => x.shown)?.id ?? 0);
    setComparing(false);
    setMessage("That version was removed.");
    onVersionsChanged();
  }

  const src = viewing === null ? null : versionPreviewUrl(photo.id, viewing);

  return (
    <div className="viewer" role="dialog" aria-modal="true" aria-label="Photo viewer">
      <div className="viewer-top">
        <div className="viewer-title">
          <strong>{photo.title || photo.filename}</strong>
          <span>
            {photo.date && `${photo.date} · `}Photo {index + 1} of {photos.length.toLocaleString()}
          </span>
        </div>
        <div className="viewer-actions">
          {props.lastChange && (
            <button className="btn dark undo" onClick={props.onUndo} title={`Undo: ${props.lastChange.summary}`}>
              ↶ Undo
            </button>
          )}
          <button className="btn dark" disabled={!current || !!saving} onClick={startEditing}>
            ✎ Edit Photo
          </button>
          {ai && ai.colorize.length > 0 && (
            <button className="btn dark" disabled={!current || !!saving} onClick={startColorizing}>
              🎨 Add Color
            </button>
          )}
          <button className="btn dark" disabled={!current || !!saving} onClick={() => setAiToolsOpen(true)}>
            ✨ Restore
          </button>
          <button
            className="btn dark"
            disabled={!!saving}
            onClick={() => props.onDelete(photo.id)}
            title="Move this photo to Recently Deleted. You can put it back later."
          >
            🗑 Delete
          </button>
          <button className="btn dark" onClick={() => setShowDetails((s) => !s)}>
            {showDetails ? "Hide Details" : "Show Details"}
          </button>
          <button className="btn" onClick={onClose}>Close</button>
        </div>
      </div>
      <div className="viewer-body">
        <div className="viewer-main">
          <div className="viewer-stage" onClick={(e) => e.target === e.currentTarget && onClose()}>
            <button className="nav prev" disabled={!hasPrev} onClick={() => onIndexChange(index - 1)} aria-label="Previous photo">‹</button>
            {comparing && current && viewing !== 0 ? (
              <CompareView
                beforeSrc={comparison.beforeSrc}
                afterSrc={versionPreviewUrl(photo.id, current.id)}
                sameShape={comparison.slider}
                beforeLabel={beforeLabel}
              />
            ) : (
              src && <img key={src} src={src} alt={photo.title || photo.filename} />
            )}
            <button className="nav next" disabled={!hasNext} onClick={() => onIndexChange(index + 1)} aria-label="Next photo">›</button>
            {saving && (
              <div className="stage-overlay" role="status">
                <div className="spinner" aria-hidden="true" />
                <p>{saving}</p>
              </div>
            )}
          </div>

          {(versions.length > 1 || message) && (
            <div className="version-bar">
              {versions.length > 1 && (
                <div className="version-strip" role="list" aria-label="Versions of this photo">
                  {versions.map((v) => (
                    <button
                      key={v.id}
                      role="listitem"
                      className={`version-chip${v.id === viewing ? " active" : ""}`}
                      onClick={() => { setViewing(v.id); setComparing(false); }}
                      aria-current={v.id === viewing}
                    >
                      <img src={versionThumbUrl(photo.id, v.id)} alt="" />
                      <span>
                        {v.label}
                        {v.is_ai && <em className="ai-badge">AI</em>}
                        {v.shown && <small>★ In album</small>}
                      </span>
                    </button>
                  ))}
                </div>
              )}
              <div className="version-actions">
                {message && <span className="version-message">{message}</span>}
                {current && viewing !== 0 && (
                  <button className="btn dark" onClick={() => setComparing((c) => !c)}>
                    {comparing ? "Stop Comparing" : before && before.id !== 0 ? "Compare with Before" : "Compare with Original"}
                  </button>
                )}
                {current && !current.shown && (
                  <button className="btn dark" onClick={() => showInAlbum(current.id)}>
                    {current.id === 0 ? "Show the Original in the Album" : "Show This Version in the Album"}
                  </button>
                )}
                {current && viewing !== 0 && (
                  <button className="btn dark" onClick={() => removeVersion(current)}>Remove This Version</button>
                )}
              </div>
            </div>
          )}
        </div>
        {showDetails && (
          <DetailsPanel photoId={photo.id} facets={props.facets} reloadKey={props.reloadKey} onSaved={props.onSaved} />
        )}
      </div>

      {colorizing && ai && (
        <ColorizeDialog
          photoId={photo.id}
          base={colorizing.base}
          models={ai.colorize}
          device={ai.device}
          initialModel={colorizing.model}
          initialStrength={colorizing.strength}
          onStart={runColorize}
          tools={ai.tools}
          onStartBest={(mode) => runAiTool(colorizing.base, "colorize", mode)}
          onClose={() => setColorizing(null)}
        />
      )}

      {aiToolsOpen && (
        <AiToolsDialog
          tools={ai?.tools ?? null}
          onStart={(task) => runAiTool(aiBase, task)}
          onOpenSettings={() => { setAiToolsOpen(false); props.onOpenSettings(); }}
          onClose={() => setAiToolsOpen(false)}
        />
      )}

      {editing && (
        <Editor
          photoId={photo.id}
          title={photo.title || photo.filename}
          base={editing.base}
          initial={editing.initial ?? NO_EDITS}
          onSave={saveEdit}
          onCancel={() => setEditing(null)}
        />
      )}
    </div>
  );
}
