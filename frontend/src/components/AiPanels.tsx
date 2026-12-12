import { useEffect, useId, useState } from "react";
import { Sparkles } from "lucide-react";
import {
  aboutTime, aiApi, versionThumbUrl,
  type AiStatus, type AiTask, type ColorizeMode, type Version,
} from "../api";

export interface AiRequest {
  base: number;
  task: AiTask | "custom";
  mode?: ColorizeMode;
  prompt?: string;
}

function NeedsPack({ what, onOpenSettings }: { what: string; onOpenSettings: () => void }) {
  return (
    <>
      <p>
        {what} needs the free <strong>Photo Restoration</strong> AI pack. It's a large download (about 20 GB) that only
        has to happen once; after that everything runs on this computer.
      </p>
      <button className="btn primary wide" onClick={onOpenSettings}>Open Settings to get it…</button>
    </>
  );
}

function useBusy() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const run = async (fn: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    try {
      await fn();
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  };
  return { busy, error, run };
}

const timeHint = (ai: AiStatus | null) =>
  `${ai?.tools.seconds ? aboutTime(ai.tools.seconds).replace(/^about/, "About") : "A minute or more"} · runs on this computer`;

const RESTORE_CHOICES: { task: AiTask; title: string; description: string }[] = [
  { task: "cleanup", title: "Clean Up Dust & Scratches", description: "Removes dust specks, spots and scratches. Leaves everything else alone." },
  { task: "restore", title: "Restore", description: "Repairs scratches, tears, creases and fading, and brings back detail. Keeps the photo's own colors or black and white." },
  { task: "restore_color", title: "Restore and Add Color", description: "Everything Restore does, plus realistic color." },
  { task: "enhance", title: "Enhance", description: "For photos in good shape: sharper and clearer, with less grain and better light." },
];

export function RestorePanel({ ai, base, onRun, onOpenSettings }: {
  ai: AiStatus | null;
  base: number;
  onRun: (r: AiRequest) => Promise<void>;
  onOpenSettings: () => void;
}) {
  const [task, setTask] = useState<AiTask>("restore");
  const { busy, error, run } = useBusy();
  return (
    <>
      <div>
        <h2>Restore</h2>
        <p className="muted">Repairs damage with AI. The result is saved as a separate version; your original scan is never changed.</p>
      </div>
      {!ai?.tools.available ? (
        <NeedsPack what="Restoring photos" onOpenSettings={onOpenSettings} />
      ) : (
        <>
          <div className="choice-list" role="radiogroup" aria-label="What should the AI do?">
            {RESTORE_CHOICES.map((c) => (
              <label key={c.task} className={`choice${c.task === task ? " selected" : ""}`}>
                <input type="radio" name="ai-task" aria-label={c.title} checked={c.task === task} onChange={() => setTask(c.task)} />
                <span>
                  <strong>{c.title}</strong>
                  <span className="muted">{c.description}</span>
                </span>
              </label>
            ))}
          </div>
          <p className="field-hint muted">Faces and small details can change a little. {timeHint(ai)}.</p>
          {error && <p className="error" role="alert">{error}</p>}
          <button className="btn primary wide" disabled={busy} onClick={() => run(() => onRun({ base, task }))}>
            {busy ? "Starting…" : RESTORE_CHOICES.find((c) => c.task === task)?.title}
          </button>
        </>
      )}
    </>
  );
}

const STRENGTHS = [
  { value: 0.6, label: "Soft" },
  { value: 1.0, label: "Normal" },
  { value: 1.3, label: "Strong" },
];

export function ColorPanel({ ai, photoId, base, initialModel, initialStrength, onRun, onQuick, onOpenSettings }: {
  ai: AiStatus | null;
  photoId: number;
  base: number;
  initialModel?: string;
  initialStrength?: number;
  onRun: (r: AiRequest) => Promise<void>;
  onQuick: (model: string, strength: number) => Promise<void>;
  onOpenSettings: () => void;
}) {
  const id = useId();
  const models = ai?.colorize ?? [];
  const best = !!ai?.tools.available;
  const [quality, setQuality] = useState<"best" | "quick">(best ? "best" : "quick");
  const [mode, setMode] = useState<ColorizeMode>(ai?.tools.colorize_mode ?? "faithful");
  const [model, setModel] = useState(models.some((m) => m.key === initialModel) ? initialModel! : models[0]?.key ?? "");
  const [strength, setStrength] = useState(
    STRENGTHS.reduce((b, s) => (Math.abs(s.value - (initialStrength ?? 1)) < Math.abs(b.value - (initialStrength ?? 1)) ? s : b)).value,
  );
  const [monochrome, setMonochrome] = useState<boolean | null>(null);
  const { busy, error, run } = useBusy();

  useEffect(() => {
    aiApi.colorizeCheck(photoId, base).then((r) => setMonochrome(r.monochrome), () => setMonochrome(null));
  }, [photoId, base]);

  if (!best && models.length === 0) {
    return (
      <>
        <h2>Add color</h2>
        <NeedsPack what="Adding color" onOpenSettings={onOpenSettings} />
      </>
    );
  }

  return (
    <>
      <div>
        <h2>Add color</h2>
        <p className="muted">
          The AI guesses colors from what it recognizes, like skies, skin and wood. A dress that was blue may come out red. The
          result is a separate version marked <em className="ai-badge">AI</em>.
        </p>
      </div>
      {monochrome === false && (
        <p className="field-hint warn" role="note">This photo already has color. Coloring it again replaces its colors with new guesses.</p>
      )}
      {best && models.length > 0 && (
        <div>
          <span className="field" id={`${id}-q`}>Quality</span>
          <div className="segmented" role="radiogroup" aria-labelledby={`${id}-q`}>
            <button role="radio" aria-checked={quality === "best"} className={`btn${quality === "best" ? " active" : ""}`} onClick={() => setQuality("best")}>
              Best
            </button>
            <button role="radio" aria-checked={quality === "quick"} className={`btn${quality === "quick" ? " active" : ""}`} onClick={() => setQuality("quick")}>
              Quick
            </button>
          </div>
        </div>
      )}
      {quality === "best" ? (
        <div className="choice-list" role="radiogroup" aria-label="How to color">
          {([
            ["faithful", "Keep the real faces (recommended)", "Only the AI's colors are used, on your photo's own detail."],
            ["repaint", "Let the AI repaint the photo", "Often more vivid, but faces and details can change slightly."],
          ] as const).map(([key, title, desc]) => (
            <label key={key} className={`choice${mode === key ? " selected" : ""}`}>
              <input type="radio" name="colorize-mode" aria-label={title} checked={mode === key} onChange={() => setMode(key)} />
              <span><strong>{title}</strong><span className="muted">{desc}</span></span>
            </label>
          ))}
        </div>
      ) : (
        <>
          <div className="choice-list" role="radiogroup" aria-label="Style">
            {models.map((m) => (
              <label key={m.key} className={`choice${m.key === model ? " selected" : ""}`}>
                <input type="radio" name="colorize-model" aria-label={m.title} checked={m.key === model} onChange={() => setModel(m.key)} />
                <span><strong>{m.title}</strong><span className="muted">{m.description}</span></span>
              </label>
            ))}
          </div>
          <div>
            <span className="field" id={`${id}-s`}>How strong should the colors be?</span>
            <div className="segmented" role="radiogroup" aria-labelledby={`${id}-s`}>
              {STRENGTHS.map((s) => (
                <button key={s.value} role="radio" aria-checked={strength === s.value} className={`btn${strength === s.value ? " active" : ""}`}
                        onClick={() => setStrength(s.value)}>
                  {s.label}
                </button>
              ))}
            </div>
          </div>
        </>
      )}
      <p className="field-hint muted">{quality === "best" ? timeHint(ai) : `A few seconds · runs on this computer's ${ai?.device ?? "processor"}`}.</p>
      {error && <p className="error" role="alert">{error}</p>}
      <button className="btn primary wide" disabled={busy || (quality === "quick" && !model)}
              onClick={() => run(() => (quality === "best" ? onRun({ base, task: "colorize", mode }) : onQuick(model, strength)))}>
        {busy ? "Starting…" : "Add Color"}
      </button>
    </>
  );
}

export const IDEAS = [
  "Colorize it and make the eyes brown",
  "Remove the crease across the middle",
  "Make the sky blue",
  "Brighten the faces",
  "Remove the date stamp in the corner",
];

export function AskPanel({ ai, photoId, versions, startFrom, onRun, onOpenSettings }: {
  ai: AiStatus | null;
  photoId: number;
  versions: Version[];
  startFrom: number;
  onRun: (r: AiRequest) => Promise<void>;
  onOpenSettings: () => void;
}) {
  const id = useId();
  const [base, setBase] = useState(startFrom);
  const [prompt, setPrompt] = useState("");
  const { busy, error, run } = useBusy();
  const earlier = versions.filter((v) => v.params?.prompt).reverse();

  return (
    <>
      <div>
        <h2>Ask AI</h2>
        <p className="muted">Say what to change in plain words. Works on any version, including colored or restored ones.</p>
      </div>
      {!ai?.tools.available ? (
        <NeedsPack what="Asking the AI for changes" onOpenSettings={onOpenSettings} />
      ) : (
        <>
          <div>
            <label className="field" htmlFor={`${id}-from`}>Start from</label>
            <select id={`${id}-from`} value={base} onChange={(e) => setBase(Number(e.target.value))}>
              {versions.map((v) => (
                <option key={v.id} value={v.id}>{v.label}{v.is_ai ? " (AI)" : ""}{v.shown ? " · in album" : ""}</option>
              ))}
            </select>
          </div>
          <div>
            <label className="field" htmlFor={`${id}-prompt`}>What should change?</label>
            <textarea
              id={`${id}-prompt`}
              rows={3}
              value={prompt}
              maxLength={500}
              placeholder="e.g. Change the person in the middle's hair to a lighter shade of blonde"
              onChange={(e) => setPrompt(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey && prompt.trim() && !busy) {
                  e.preventDefault();
                  void run(() => onRun({ base, task: "custom", prompt: prompt.trim() }));
                }
              }}
            />
          </div>
          <div>
            <span className="field">Ideas</span>
            <div className="idea-list">
              {IDEAS.map((idea) => <button key={idea} onClick={() => setPrompt(idea)}>{idea}</button>)}
            </div>
          </div>
          {error && <p className="error" role="alert">{error}</p>}
          <button className="btn primary wide" disabled={busy || !prompt.trim()} onClick={() => run(() => onRun({ base, task: "custom", prompt: prompt.trim() }))}>
            <Sparkles size={18} aria-hidden="true" /> {busy ? "Starting…" : "Make change"}
          </button>
          <p className="field-hint muted" style={{ textAlign: "center", marginTop: -6 }}>{timeHint(ai)}</p>
          {earlier.length > 0 && (
            <ul className="history-list" aria-label="Earlier requests for this photo">
              <li className="muted" style={{ fontSize: "0.85rem" }}>Earlier requests for this photo</li>
              {earlier.map((v) => (
                <li key={v.id}>
                  <button onClick={() => setPrompt(v.params?.prompt ?? "")} title="Use these words again">
                    <img src={versionThumbUrl(photoId, v.id)} alt="" />
                    <span>{v.params?.prompt}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </>
  );
}
