import { useCallback, useEffect, useRef, useState } from "react";
import {
  ArrowLeft, ChevronLeft, ChevronRight, Ellipsis, PanelRightClose, PanelRightOpen, Palette, Pencil, Sparkles, Undo2, Wand2,
} from "lucide-react";
import {
  NO_EDITS,
  renderUrl,
  sameEdits,
  aiApi,
  thumbUrl,
  type AiStatus,
  versionApi,
  versionPreviewUrl,
  waitForJob,
  type EditParams,
  type Facets,
  type LastChange,
  type PhotoDetail,
  type PhotoSummary,
  type Version,
} from "../api";
import type { AiRequest } from "./AiPanels";
import CompareView from "./CompareView";
import DetailsPanel from "./DetailsPanel";
import Editor, { type Tool } from "./Editor";
import MenuButton, { type MenuItem } from "./MenuButton";
import SendToFamilyDialog from "./SendToFamilyDialog";

interface Props {
  photos: PhotoSummary[];
  index: number;
  backLabel: string; // where the back button returns to, e.g. "All photos" or "Map"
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

interface Editing {
  tool: Tool;
  base: number;
  initial: EditParams;
}

const FILMSTRIP = 7; // thumbnails either side of the current photo

export default function Viewer(props: Props) {
  const { photos, index, onIndexChange, onClose, onVersionsChanged } = props;
  const photo = photos[index];
  const title = photo.title || photo.filename;
  const hasPrev = index > 0;
  const hasNext = index < photos.length - 1;
  const [showDetails, setShowDetails] = useState(() => localStorage.getItem("showDetails") !== "0");
  const [versions, setVersions] = useState<Version[]>([]);
  const [viewing, setViewing] = useState<number | null>(null);
  const [comparing, setComparing] = useState(false);
  const [editing, setEditing] = useState<Editing | null>(null);
  const [working, setWorking] = useState<string | null>(null);
  const [message, setMessage] = useState<{ text: string; bad?: boolean } | null>(null);
  const [ai, setAi] = useState<AiStatus | null>(null);
  // An AI result that's just been made: keep it, try again or discard it.
  const [fresh, setFresh] = useState<{ versionId: number; request: AiRequest } | null>(null);
  const [prompt, setPrompt] = useState("");
  const [sending, setSending] = useState<Version | null>(null); // to an album on someone's family website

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
    setFresh(null);
    setPrompt("");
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
  // Restore and color start from the photo itself, never from another AI result.
  const aiBase = current ? (current.is_ai ? current.base ?? 0 : current.id) : 0;
  const busy = !!working;

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (editing || working) return; // the editor handles its own keys
      if (document.querySelector(".modal")) return;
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
  }, [index, hasPrev, hasNext, onIndexChange, onClose, editing, working, comparing]);

  // Warm the cache for the neighbours so paging feels instant.
  useEffect(() => {
    for (const n of [photos[index - 1], photos[index + 1]]) {
      if (n) new Image().src = `/api/photos/${n.id}/preview?v=${n.v}`;
    }
  }, [photos, index]);

  function openEditor(tool: Tool) {
    if (!current) return;
    // Refining an earlier edit starts from its settings on the same base, so
    // the photo is only ever processed once from the best source.
    if (current.kind === "edit" && current.params) {
      setEditing({ tool, base: current.base ?? 0, initial: current.params });
    } else {
      setEditing({ tool, base: current.id, initial: NO_EDITS });
    }
  }

  /** Wait for a job that makes a new version, then show it. */
  async function follow(jobId: number, start: string, what: string, afterwards: (versionId: number) => void) {
    setMessage(null);
    setFresh(null);
    setWorking(start);
    try {
      const job = await waitForJob(jobId, (j) => j.message && setWorking(j.message));
      if (job.status === "done" && job.result?.version_id) {
        await loadVersions(job.result.version_id);
        onVersionsChanged();
        afterwards(job.result.version_id);
      } else if (job.status === "cancelled") {
        setMessage({ text: `${what} was stopped.` });
      } else {
        setMessage({ text: `${what} didn't work: ${job.error ?? "unknown problem"}`, bad: true });
      }
    } finally {
      setWorking(null);
    }
  }

  async function saveEdit(params: EditParams) {
    if (!editing) return;
    const { job_id } = await versionApi.saveEdit(photo.id, editing.base, params);
    setEditing(null);
    await follow(job_id, "Saving your edited photo…", "Saving", () =>
      setMessage({ text: "Saved as a new version and shown in the album. Your original scan is unchanged." }),
    );
  }

  async function runAi(request: AiRequest) {
    const { job_id } = await aiApi.edit(photo.id, request.base, request.task, request.mode, request.prompt);
    setEditing(null);
    await follow(job_id, "Starting the AI…", "The AI", (versionId) => {
      setComparing(true);
      setFresh({ versionId, request });
    });
  }

  async function quickColor(base: number, model: string, strength: number) {
    const { job_id } = await aiApi.colorize(photo.id, base, model, strength);
    setEditing(null);
    await follow(job_id, "Adding color…", "Adding color", (versionId) => {
      setComparing(true);
      setFresh({ versionId, request: { base, task: "colorize" } });
    });
  }

  async function submitPrompt(e: React.FormEvent) {
    e.preventDefault();
    const text = prompt.trim();
    if (!text || viewing === null || busy) return;
    try {
      await runAi({ base: viewing, task: "custom", prompt: text });
      setPrompt("");
    } catch (err) {
      setMessage({ text: (err as Error).message, bad: true });
    }
  }

  async function keepFresh() {
    if (!fresh) return;
    await showInAlbum(fresh.versionId);
    setFresh(null);
    setComparing(false);
  }

  async function discardFresh() {
    if (!fresh) return;
    const { versions } = await versionApi.remove(photo.id, fresh.versionId);
    setVersions(versions);
    setViewing(versions.find((x) => x.shown)?.id ?? 0);
    setFresh(null);
    setComparing(false);
    setMessage({ text: "The AI result was discarded." });
    onVersionsChanged();
  }

  async function tryAgain() {
    if (!fresh) return;
    const { request, versionId } = fresh;
    setFresh(null);
    setWorking("Starting the AI…");
    // The old attempt goes away; the new one takes its place.
    await versionApi.remove(photo.id, versionId).catch(() => undefined);
    try {
      await runAi(request);
    } catch (err) {
      setMessage({ text: (err as Error).message, bad: true });
    }
  }

  async function showInAlbum(id: number) {
    const { versions } = await versionApi.show(photo.id, id);
    setVersions(versions);
    setMessage({ text: id === 0 ? "The original scan is now shown in the album." : "This version is now shown in the album." });
    onVersionsChanged();
  }

  async function removeVersion(v: Version) {
    if (!window.confirm(`Remove the “${v.label}” version? The original scan is not affected.`)) return;
    const { versions } = await versionApi.remove(photo.id, v.id);
    setVersions(versions);
    setViewing(versions.find((x) => x.shown)?.id ?? 0);
    setComparing(false);
    setFresh(null);
    setMessage({ text: "That version was removed." });
    onVersionsChanged();
  }

  const menu: MenuItem[] = [];
  if (props.lastChange) menu.push({ label: `Undo: ${props.lastChange.summary}`, onSelect: props.onUndo });
  if (current && !current.shown) {
    menu.push({ label: current.id === 0 ? "Show the original in the album" : "Show this version in the album", onSelect: () => showInAlbum(current.id) });
  }
  if (current && viewing !== 0) {
    menu.push({ label: comparing ? "Stop comparing" : before && before.id !== 0 ? "Compare with before" : "Compare with the original", onSelect: () => setComparing((c) => !c) });
    menu.push({ label: "Remove this version", onSelect: () => removeVersion(current) });
  }
  if (current) menu.push({ label: "Send to a family album…", disabled: busy, onSelect: () => setSending(current) });
  menu.push({ label: "Delete photo…", danger: true, separatorBefore: menu.length > 0, disabled: busy, onSelect: () => props.onDelete(photo.id) });

  const src = viewing === null ? null : versionPreviewUrl(photo.id, viewing);
  const strip = photos.slice(Math.max(0, index - FILMSTRIP), index + FILMSTRIP + 1);
  const stripStart = Math.max(0, index - FILMSTRIP);
  const canAsk = !!ai?.tools.available;

  return (
    <div className="viewer" role="dialog" aria-modal="true" aria-label={title}>
      <div className="viewer-main">
        <div className="viewer-top">
          <button className="btn back" onClick={onClose}>
            <ArrowLeft size={20} aria-hidden="true" /> {props.backLabel}
          </button>
          <span className="counter">{index + 1} of {photos.length.toLocaleString()}</span>
          <span className="spacer" />
          {props.lastChange && (
            <button className="btn ghost" onClick={props.onUndo} title={`Undo: ${props.lastChange.summary}`}>
              <Undo2 size={18} aria-hidden="true" /> Undo
            </button>
          )}
          <button className="btn" disabled={!current || busy} onClick={() => openEditor("adjust")}>
            <Pencil size={18} aria-hidden="true" /> Edit
          </button>
          <button className="btn" disabled={!current || busy} onClick={() => openEditor("restore")}>
            <Wand2 size={18} aria-hidden="true" /> Restore
          </button>
          <button className="btn" disabled={!current || busy} onClick={() => openEditor("color")}>
            <Palette size={18} aria-hidden="true" /> Add color
          </button>
          <MenuButton label="More actions" className="btn icon" items={menu}>
            <Ellipsis size={20} aria-hidden="true" />
          </MenuButton>
          <button className="btn icon ghost" onClick={() => setShowDetails((s) => !s)}
                  aria-pressed={showDetails} aria-label={showDetails ? "Hide details" : "Show details"}
                  title={showDetails ? "Hide details" : "Show details"}>
            {showDetails ? <PanelRightClose size={20} aria-hidden="true" /> : <PanelRightOpen size={20} aria-hidden="true" />}
          </button>
        </div>

        <div className="viewer-stage" onClick={(e) => e.target === e.currentTarget && onClose()}>
          <button className="nav-round" disabled={!hasPrev} onClick={() => onIndexChange(index - 1)} aria-label="Previous photo">
            <ChevronLeft size={26} aria-hidden="true" />
          </button>
          {comparing && current && viewing !== 0 ? (
            <CompareView
              beforeSrc={comparison.beforeSrc}
              afterSrc={versionPreviewUrl(photo.id, current.id)}
              sameShape={comparison.slider}
              beforeLabel={beforeLabel}
            />
          ) : (
            src && <img key={src} src={src} alt={title} />
          )}
          <button className="nav-round" disabled={!hasNext} onClick={() => onIndexChange(index + 1)} aria-label="Next photo">
            <ChevronRight size={26} aria-hidden="true" />
          </button>
          {working && (
            <div className="stage-overlay" role="status">
              <div className="spinner" aria-hidden="true" />
              <p>{working}</p>
            </div>
          )}
        </div>

        <div className="viewer-under">
          {versions.length > 1 && (
            <div className="version-row">
              <div className="pill-switch" role="radiogroup" aria-label="Versions of this photo">
                {versions.map((v) => (
                  <button key={v.id} role="radio" aria-checked={v.id === viewing}
                          title={v.shown ? "Shown in the album" : undefined}
                          onClick={() => { setViewing(v.id); setComparing(false); }}>
                    {v.shown && <span className="star" aria-label="In album">★</span>}
                    {v.id === 0 ? "Original" : v.label}
                    {v.is_ai && <em className="ai-badge">AI</em>}
                  </button>
                ))}
              </div>
              {current && viewing !== 0 && !fresh && (
                <button className="btn small ghost" onClick={() => setComparing((c) => !c)} aria-pressed={comparing}>
                  {comparing ? "Stop comparing" : "Compare"}
                </button>
              )}
            </div>
          )}

          {fresh && fresh.versionId === viewing ? (
            <div className="result-bar" role="group" aria-label="New AI result">
              <span className="muted">Do you like the new version?</span>
              <button className="btn light" disabled={busy} onClick={keepFresh}>Keep this result</button>
              <button className="btn" disabled={busy} onClick={tryAgain}>Try again</button>
              <button className="btn ghost" disabled={busy} onClick={discardFresh}>Discard</button>
            </div>
          ) : (
            message && (
              <p className={`viewer-message${message.bad ? " bad" : ""}`} role="status">{message.text}</p>
            )
          )}

          {canAsk && !fresh && (
            <>
              <form className="prompt-bar" onSubmit={submitPrompt}>
                <Sparkles size={20} aria-hidden="true" />
                <input
                  value={prompt}
                  onChange={(e) => setPrompt(e.target.value)}
                  maxLength={500}
                  disabled={busy || viewing === null}
                  aria-label="Describe a change for the AI to make"
                  placeholder="Describe a change, like “make the sky a softer blue”"
                />
                <button className="btn primary small" disabled={!prompt.trim() || busy}>Make change</button>
              </form>
              <p className="prompt-hint">Starts from the version you're looking at. Your original scan stays safe.</p>
            </>
          )}
        </div>

        {photos.length > 1 && (
          <nav className="filmstrip" aria-label="Nearby photos">
            {strip.map((p, i) => (
              <button key={p.id} aria-current={stripStart + i === index} aria-label={`Open ${p.title || p.filename}`}
                      onClick={() => onIndexChange(stripStart + i)}>
                <img src={thumbUrl(p)} alt="" loading="lazy" />
              </button>
            ))}
          </nav>
        )}
      </div>

      {showDetails && (
        <DetailsPanel photoId={photo.id} position={`Photo ${index + 1} of ${photos.length.toLocaleString()}`}
                      facets={props.facets} reloadKey={props.reloadKey} onSaved={props.onSaved} />
      )}

      {sending && <SendToFamilyDialog photoId={photo.id} version={sending} onClose={() => setSending(null)} />}

      {editing && (
        <Editor
          photoId={photo.id}
          title={title}
          tool={editing.tool}
          versions={versions}
          viewing={viewing ?? 0}
          base={editing.base}
          initial={editing.initial}
          aiBase={aiBase}
          colorize={current?.kind === "colorize" ? { model: current.params?.model, strength: current.params?.strength } : undefined}
          ai={ai}
          onSave={saveEdit}
          onCancel={() => setEditing(null)}
          onRunAi={runAi}
          onQuickColor={quickColor}
          onOpenSettings={() => { setEditing(null); props.onOpenSettings(); }}
        />
      )}
    </div>
  );
}
