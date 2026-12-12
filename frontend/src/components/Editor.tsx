import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Crop, Palette, RotateCcw, RotateCw, SlidersHorizontal, Sparkles, Wand2 } from "lucide-react";
import {
  NO_EDITS,
  renderUrl,
  sameEdits,
  versionApi,
  versionPreviewUrl,
  type AiStatus,
  type EditParams,
  type Version,
} from "../api";
import { AskPanel, ColorPanel, RestorePanel, type AiRequest } from "./AiPanels";
import CropOverlay, { type Rect } from "./CropOverlay";

export type Tool = "adjust" | "crop" | "restore" | "color" | "ask";

interface Props {
  photoId: number;
  title: string;
  tool: Tool;
  versions: Version[];
  viewing: number; // the version on screen when editing started
  base: number; // version the adjustments apply to (0 = original scan)
  initial: EditParams; // e.g. the settings of an earlier edit being refined
  aiBase: number; // AI tools start from the photo itself, never another AI result
  colorize?: { model?: string; strength?: number };
  ai: AiStatus | null;
  onSave: (params: EditParams) => Promise<void>;
  onCancel: () => void;
  onRunAi: (r: AiRequest) => Promise<void>;
  onQuickColor: (base: number, model: string, strength: number) => Promise<void>;
  onOpenSettings: () => void;
}

const TOOLS: { tool: Tool; label: string; Icon: typeof Crop }[] = [
  { tool: "adjust", label: "Adjust", Icon: SlidersHorizontal },
  { tool: "crop", label: "Crop & turn", Icon: Crop },
  { tool: "restore", label: "Restore", Icon: Wand2 },
  { tool: "color", label: "Add color", Icon: Palette },
  { tool: "ask", label: "Ask AI", Icon: Sparkles },
];

/** Turn a crop box along with the photo when it's turned a quarter. */
function turnCrop(crop: Rect | null, clockwise: boolean): Rect | null {
  if (!crop) return null;
  const [x, y, w, h] = crop;
  return clockwise ? [1 - y - h, x, h, w] : [y, 1 - x - w, h, w];
}

export default function Editor(props: Props) {
  const { photoId, title, base, initial, onSave, onCancel } = props;
  const [tool, setTool] = useState<Tool>(props.tool);
  const [params, setParams] = useState<EditParams>(initial);
  const [comparing, setComparing] = useState(false);
  const [shownSrc, setShownSrc] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState<"" | "straighten" | "save">("");
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const stageRef = useRef<HTMLDivElement>(null);
  const [stageSize, setStageSize] = useState(1200);

  const cropping = tool === "crop";
  const adjusting = tool === "adjust" || tool === "crop";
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
      if (e.key !== "Escape" || busy) return;
      const t = e.target as HTMLElement;
      if (t && ["INPUT", "TEXTAREA", "SELECT"].includes(t.tagName)) {
        t.blur();
        return;
      }
      if (cropping) setTool("adjust");
      else cancel();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  function cancel() {
    if (dirty && !window.confirm("Leave without saving? Your changes to this photo will be lost.")) return;
    onCancel();
  }

  /** AI tools work on a saved version; unsaved adjustments would be lost. */
  async function runAi(r: AiRequest) {
    if (dirty && !window.confirm("Your adjustments haven't been saved and will be lost. Go ahead with the AI anyway?")) return;
    await props.onRunAi(r);
  }

  function turn(clockwise: boolean) {
    setParams((p) => ({ ...p, rotate: (p.rotate + (clockwise ? 90 : 270)) % 360, crop: turnCrop(p.crop, clockwise) }));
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

  const slider = (key: "brightness" | "contrast" | "exposure" | "straighten", label: string, min: number, max: number, step: number,
    format: (v: number) => string) => (
    <div className="slider-row">
      <label htmlFor={`edit-${key}`}>
        {label} <span className="muted">{format(params[key])}</span>
      </label>
      <input id={`edit-${key}`} type="range" min={min} max={max} step={step} value={params[key]}
             onChange={(e) => set({ [key]: Number(e.target.value) } as Partial<EditParams>)}
             onDoubleClick={() => set({ [key]: 0 } as Partial<EditParams>)} />
    </div>
  );
  const signed = (v: number) => (v > 0 ? `+${v}` : `${v}`);

  // What the stage shows: the adjusted preview, or the version an AI tool will start from.
  const aiStart = tool === "ask" ? props.viewing : props.aiBase;
  const stageSrc = adjusting ? (comparing ? versionPreviewUrl(photoId, base) : shownSrc) : versionPreviewUrl(photoId, aiStart);

  return (
    <div className="editor" role="dialog" aria-modal="true" aria-label={`Edit ${title}`}>
      <div className="editor-top">
        <button className="btn" disabled={busy === "save"} onClick={cancel}>Cancel</button>
        <div className="editor-title">
          <strong>{title}</strong>
          <span>Your original scan is never changed</span>
        </div>
        <button className="btn primary" disabled={!changed || !dirty || busy === "save"} onClick={save}
                title={adjusting ? undefined : "Saves your adjustments. The AI tools save their own results."}>
          {busy === "save" ? "Saving…" : "Save as New Version"}
        </button>
      </div>

      <div className="editor-body">
        <nav className="tool-rail" aria-label="Tools">
          {TOOLS.map(({ tool: t, label, Icon }) => (
            <button key={t} aria-pressed={tool === t} onClick={() => setTool(t)}>
              <Icon size={22} aria-hidden="true" />
              {label}
            </button>
          ))}
        </nav>

        <section className="tool-panel" aria-label={TOOLS.find((t) => t.tool === tool)?.label}>
          {error && adjusting && <p className="error">{error}</p>}
          {tool === "adjust" && (
            <>
              <h2>Adjust</h2>
              <label className="check">
                <input type="checkbox" checked={params.auto_levels} onChange={(e) => set({ auto_levels: e.target.checked })} />
                <span>
                  <strong>Fix faded colors</strong>
                  <br />
                  <span className="muted">Restores contrast and removes yellow or pink tints from old prints.</span>
                </span>
              </label>
              {slider("brightness", "Brightness", -100, 100, 1, signed)}
              {slider("contrast", "Contrast", -100, 100, 1, signed)}
              {slider("exposure", "Exposure", -2, 2, 0.05, (v) => (v > 0 ? `+${v.toFixed(2)}` : v.toFixed(2)))}
              <h3>Straighten</h3>
              {slider("straighten", "Tilt", -15, 15, 0.1, (v) => `${v.toFixed(1)}°`)}
              <button className="btn small" disabled={busy !== ""} onClick={autoStraighten}>
                {busy === "straighten" ? "Looking…" : "Straighten Automatically"}
              </button>
              {notice && <p className="field-hint ok">{notice}</p>}
              <p className="field-hint muted">Tip: double-click a slider to reset it.</p>
              <button className="btn" disabled={!changed} onClick={() => setParams(NO_EDITS)}>Reset Everything</button>
            </>
          )}
          {tool === "crop" && (
            <>
              <h2>Crop & turn</h2>
              <h3>Turn</h3>
              <div className="button-pair">
                <button className="btn" onClick={() => turn(false)}><RotateCcw size={18} aria-hidden="true" /> Turn Left</button>
                <button className="btn" onClick={() => turn(true)}><RotateCw size={18} aria-hidden="true" /> Turn Right</button>
              </div>
              <h3>Crop</h3>
              <p className="field-hint muted">Drag the corners or edges of the box on the photo. Drag the middle to move it.</p>
              <div className="button-pair">
                <button className="btn" disabled={!params.crop} onClick={() => set({ crop: null })}>Remove Crop</button>
                <button className="btn primary" onClick={() => setTool("adjust")}>Done Cropping</button>
              </div>
            </>
          )}
          {tool === "restore" && (
            <RestorePanel ai={props.ai} base={props.aiBase} onRun={runAi} onOpenSettings={props.onOpenSettings} />
          )}
          {tool === "color" && (
            <ColorPanel
              ai={props.ai}
              photoId={photoId}
              base={props.aiBase}
              initialModel={props.colorize?.model}
              initialStrength={props.colorize?.strength}
              onRun={runAi}
              onQuick={async (model, strength) => {
                if (dirty && !window.confirm("Your adjustments haven't been saved and will be lost. Go ahead anyway?")) return;
                await props.onQuickColor(props.aiBase, model, strength);
              }}
              onOpenSettings={props.onOpenSettings}
            />
          )}
          {tool === "ask" && (
            <AskPanel ai={props.ai} photoId={photoId} versions={props.versions} startFrom={props.viewing}
                      onRun={runAi} onOpenSettings={props.onOpenSettings} />
          )}
        </section>

        <div className="editor-stage" ref={stageRef}>
          {stageSrc && (
            <div className="editor-image">
              <img src={stageSrc} alt={title} draggable={false} />
              {cropping && !comparing && (
                <CropOverlay rect={params.crop ?? [0, 0, 1, 1]} onChange={(crop) => set({ crop })} />
              )}
            </div>
          )}
          {adjusting && loading && <div className="editor-loading">Updating…</div>}
          {comparing && <div className="editor-badge">Before</div>}
          {adjusting && (
            <div className="stage-tools">
              <button
                className="btn"
                onPointerDown={() => setComparing(true)}
                onPointerUp={() => setComparing(false)}
                onPointerLeave={() => setComparing(false)}
                onKeyDown={(e) => e.key === " " && setComparing(true)}
                onKeyUp={() => setComparing(false)}
              >
                Hold to See Before
              </button>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
