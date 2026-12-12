import { useEffect, useLayoutEffect, useRef, useState } from "react";
import {
  NO_EDITS,
  renderUrl,
  sameEdits,
  versionApi,
  versionPreviewUrl,
  type EditParams,
} from "../api";
import CropOverlay, { type Rect } from "./CropOverlay";

interface Props {
  photoId: number;
  title: string;
  base: number; // version the edits apply to (0 = original scan)
  initial: EditParams; // e.g. the settings of an earlier edit being refined
  onSave: (params: EditParams) => Promise<void>;
  onCancel: () => void;
}

/** Turn a crop box along with the photo when it's turned a quarter. */
function turnCrop(crop: Rect | null, clockwise: boolean): Rect | null {
  if (!crop) return null;
  const [x, y, w, h] = crop;
  return clockwise ? [1 - y - h, x, h, w] : [y, 1 - x - w, h, w];
}

export default function Editor({ photoId, title, base, initial, onSave, onCancel }: Props) {
  const [params, setParams] = useState<EditParams>(initial);
  const [cropping, setCropping] = useState(false);
  const [comparing, setComparing] = useState(false);
  const [shownSrc, setShownSrc] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState<"" | "straighten" | "save">("");
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const stageRef = useRef<HTMLDivElement>(null);
  const [stageSize, setStageSize] = useState(1200);

  const changed = !sameEdits(params, NO_EDITS);
  const dirty = !sameEdits(params, initial);
  const set = (patch: Partial<EditParams>) => setParams((p) => ({ ...p, ...patch }));

  useLayoutEffect(() => {
    const el = stageRef.current;
    if (!el) return;
    const measure = () =>
      setStageSize(Math.min(2048, Math.max(el.clientWidth, el.clientHeight) * (window.devicePixelRatio || 1)));
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  // Render a preview after changes settle; swap it in only once loaded (no flicker).
  useEffect(() => {
    setLoading(true);
    let cancelled = false;
    const timer = window.setTimeout(() => {
      const url = renderUrl(photoId, base, params, !cropping, stageSize);
      const img = new Image();
      img.onload = () => {
        if (cancelled) return;
        setShownSrc(url);
        setLoading(false);
      };
      img.onerror = () => !cancelled && (setLoading(false), setError("The preview couldn't be shown."));
      img.src = url;
    }, 120);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [photoId, base, params, cropping, stageSize]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !busy) {
        if (cropping) setCropping(false);
        else cancel();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  function cancel() {
    if (dirty && !window.confirm("Leave without saving? Your changes to this photo will be lost.")) return;
    onCancel();
  }

  function turn(clockwise: boolean) {
    setParams((p) => ({
      ...p,
      rotate: (p.rotate + (clockwise ? 90 : 270)) % 360,
      crop: turnCrop(p.crop, clockwise),
    }));
  }

  async function autoStraighten() {
    setBusy("straighten");
    setNotice(null);
    try {
      const { angle } = await versionApi.autoStraighten(photoId, base);
      set({ straighten: angle });
      setNotice(angle === 0 ? "This photo already looks straight." : `Turned ${Math.abs(angle)}° to level it.`);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy("");
    }
  }

  async function save() {
    setBusy("save");
    setError(null);
    try {
      await onSave(params);
    } catch (e) {
      setError((e as Error).message);
      setBusy("");
    }
  }

  const slider = (
    key: "brightness" | "contrast" | "exposure" | "straighten",
    label: string,
    min: number,
    max: number,
    step: number,
    format: (v: number) => string,
  ) => (
    <div className="slider-row">
      <label htmlFor={`edit-${key}`}>
        {label} <span className="muted">{format(params[key])}</span>
      </label>
      <input
        id={`edit-${key}`}
        type="range"
        min={min}
        max={max}
        step={step}
        value={params[key]}
        onChange={(e) => set({ [key]: Number(e.target.value) } as Partial<EditParams>)}
        onDoubleClick={() => set({ [key]: 0 } as Partial<EditParams>)}
      />
    </div>
  );

  const signed = (v: number) => (v > 0 ? `+${v}` : `${v}`);

  return (
    <div className="editor" role="dialog" aria-modal="true" aria-label={`Edit ${title}`}>
      <div className="viewer-top">
        <div className="viewer-title">
          <strong>Editing: {title}</strong>
          <span>Your original scan is never changed. Saving creates a new version.</span>
        </div>
        <div className="viewer-actions">
          <button
            className="btn dark"
            onPointerDown={() => setComparing(true)}
            onPointerUp={() => setComparing(false)}
            onPointerLeave={() => setComparing(false)}
            onKeyDown={(e) => e.key === " " && setComparing(true)}
            onKeyUp={() => setComparing(false)}
          >
            Hold to See Before
          </button>
          <button className="btn" disabled={busy === "save"} onClick={cancel}>Cancel</button>
          <button className="btn primary" disabled={!changed || !dirty || busy === "save"} onClick={save}>
            {busy === "save" ? "Saving…" : "Save as New Version"}
          </button>
        </div>
      </div>

      <div className="viewer-body">
        <div className="editor-stage" ref={stageRef}>
          {shownSrc && (
            <div className="editor-image">
              <img src={comparing ? versionPreviewUrl(photoId, base) : shownSrc} alt={title} draggable={false} />
              {cropping && !comparing && (
                <CropOverlay rect={params.crop ?? [0, 0, 1, 1]} onChange={(crop) => set({ crop })} />
              )}
            </div>
          )}
          {loading && <div className="editor-loading">Updating…</div>}
          {comparing && <div className="editor-badge">Before</div>}
        </div>

        <aside className="details editor-panel" aria-label="Edit controls">
          {error && <p className="error">{error}</p>}

          <h3>Turn</h3>
          <div className="button-pair">
            <button className="btn" onClick={() => turn(false)}>⟲ Turn Left</button>
            <button className="btn" onClick={() => turn(true)}>⟳ Turn Right</button>
          </div>

          <h3>Straighten</h3>
          {slider("straighten", "Tilt", -15, 15, 0.1, (v) => `${v.toFixed(1)}°`)}
          <button className="btn small" disabled={busy !== ""} onClick={autoStraighten}>
            {busy === "straighten" ? "Looking…" : "Straighten Automatically"}
          </button>
          {notice && <p className="field-hint ok">{notice}</p>}

          <h3>Crop</h3>
          {cropping ? (
            <>
              <p className="field-hint muted">Drag the corners or edges. Drag the middle to move the box.</p>
              <div className="button-pair">
                <button className="btn primary" onClick={() => setCropping(false)}>Done Cropping</button>
                <button className="btn" onClick={() => { set({ crop: null }); setCropping(false); }}>Remove Crop</button>
              </div>
            </>
          ) : (
            <button className="btn" onClick={() => setCropping(true)}>
              {params.crop ? "Change Crop" : "Crop Photo"}
            </button>
          )}

          <h3>Light &amp; Colour</h3>
          <label className="check">
            <input type="checkbox" checked={params.auto_levels} onChange={(e) => set({ auto_levels: e.target.checked })} />
            <span>
              <strong>Fix faded colours</strong>
              <br />
              <span className="muted">Restores contrast and removes yellow or pink tints from old prints.</span>
            </span>
          </label>
          {slider("brightness", "Brightness", -100, 100, 1, signed)}
          {slider("contrast", "Contrast", -100, 100, 1, signed)}
          {slider("exposure", "Exposure", -2, 2, 0.05, (v) => (v > 0 ? `+${v.toFixed(2)}` : v.toFixed(2)))}
          <p className="field-hint muted">Tip: double-click a slider to reset it.</p>

          <button className="btn" disabled={!changed} onClick={() => { setParams(NO_EDITS); setCropping(false); }}>
            Reset Everything
          </button>
        </aside>
      </div>
    </div>
  );
}
