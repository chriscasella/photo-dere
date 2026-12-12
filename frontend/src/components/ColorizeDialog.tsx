import { useEffect, useId, useState } from "react";
import { aboutTime, aiApi, type AiModel, type AiTools, type ColorizeMode } from "../api";

interface Props {
  photoId: number;
  base: number;
  models: AiModel[];
  device: string;
  initialModel?: string;
  initialStrength?: number;
  onStart: (model: string, strength: number) => Promise<void>;
  /** The big AI model, when it's set up: "best" quality. */
  tools?: AiTools | null;
  onStartBest?: (mode: ColorizeMode) => Promise<void>;
  onClose: () => void;
}

const STRENGTHS = [
  { value: 0.6, label: "Soft" },
  { value: 1.0, label: "Normal" },
  { value: 1.3, label: "Strong" },
];

export default function ColorizeDialog({ photoId, base, models, device, initialModel, initialStrength, onStart, tools, onStartBest, onClose }: Props) {
  const ids = { title: useId(), strength: useId() };
  const bestAvailable = !!tools?.available && !!onStartBest;
  const [quality, setQuality] = useState<"best" | "quick">(bestAvailable ? "best" : "quick");
  const [mode, setMode] = useState<ColorizeMode>(tools?.colorize_mode ?? "faithful");
  const [model, setModel] = useState(
    models.some((m) => m.key === initialModel) ? initialModel! : models[0]?.key ?? "",
  );
  const [strength, setStrength] = useState(
    STRENGTHS.reduce((best, s) => (Math.abs(s.value - (initialStrength ?? 1)) < Math.abs(best.value - (initialStrength ?? 1)) ? s : best)).value,
  );
  const [monochrome, setMonochrome] = useState<boolean | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    aiApi.colorizeCheck(photoId, base).then((r) => setMonochrome(r.monochrome), () => setMonochrome(null));
  }, [photoId, base]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && !busy && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [busy, onClose]);

  async function start() {
    setBusy(true);
    setError(null);
    try {
      if (quality === "best" && onStartBest) await onStartBest(mode);
      else await onStart(model, strength);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setBusy(false);
    }
  }

  return (
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && !busy && onClose()}>
      <div className="modal colorize-dialog" role="dialog" aria-modal="true" aria-labelledby={ids.title}>
        <h2 id={ids.title}>Add Color with AI</h2>
        <p className="muted">
          The computer guesses colors from what it recognizes, like skies, skin, grass and wood. The guesses are
          often convincing but can be wrong: a dress that was blue may come out red. The new picture is saved as a
          separate version marked <em className="ai-badge">AI</em>, and your original scan is never changed.
        </p>
        {monochrome === false && (
          <p className="field-hint warn" role="note">
            This photo already has color. Colorizing replaces its colors with new guesses. This works best for
            black-and-white and sepia photos.
          </p>
        )}

        {bestAvailable && (
          <>
            <span className="field" id={`${ids.title}-q`}>Quality</span>
            <div className="segmented" role="radiogroup" aria-labelledby={`${ids.title}-q`}>
              <button role="radio" aria-checked={quality === "best"} className={`btn${quality === "best" ? " active" : ""}`}
                      onClick={() => setQuality("best")}>
                Best ({tools?.seconds ? aboutTime(tools.seconds).replace("about ", "~") : "a minute or more"})
              </button>
              <button role="radio" aria-checked={quality === "quick"} className={`btn${quality === "quick" ? " active" : ""}`}
                      onClick={() => setQuality("quick")}>
                Quick (seconds)
              </button>
            </div>
          </>
        )}

        {quality === "best" ? (
          <div className="choice-list" role="radiogroup" aria-label="How to color">
            {([
              ["faithful", "Keep the real faces (recommended)",
                "Only the AI's colors are used, on your photo's own detail. Faces stay exactly as they were."],
              ["repaint", "Let the AI repaint the photo",
                "Often more vivid and polished, but faces and details can change slightly."],
            ] as const).map(([key, title, desc]) => (
              <label key={key} className={`choice${mode === key ? " selected" : ""}`}>
                <input type="radio" name="colorize-mode" aria-label={title} aria-describedby={`${ids.title}-${key}`}
                       checked={mode === key} onChange={() => setMode(key)} />
                <span><strong>{title}</strong><span className="muted" id={`${ids.title}-${key}`}>{desc}</span></span>
              </label>
            ))}
          </div>
        ) : (
        <>
        <span className="field">Style</span>
        <div className="choice-list" role="radiogroup" aria-label="Style">
          {models.map((m) => (
            <label key={m.key} className={`choice${m.key === model ? " selected" : ""}`}>
              <input
                type="radio"
                name="colorize-model"
                aria-label={m.title}
                aria-describedby={`${ids.title}-${m.key}`}
                checked={m.key === model}
                onChange={() => setModel(m.key)}
              />
              <span>
                <strong>{m.title}</strong>
                <span className="muted" id={`${ids.title}-${m.key}`}>{m.description}</span>
              </span>
            </label>
          ))}
        </div>

        <span className="field" id={ids.strength}>How strong should the colors be?</span>
        <div className="segmented" role="radiogroup" aria-labelledby={ids.strength}>
          {STRENGTHS.map((s) => (
            <button
              key={s.value}
              role="radio"
              aria-checked={strength === s.value}
              className={`btn${strength === s.value ? " active" : ""}`}
              onClick={() => setStrength(s.value)}
            >
              {s.label}
            </button>
          ))}
        </div>
        </>
        )}

        <p className="field-hint muted">Runs on this computer's {device}. Nothing is sent over the internet.</p>
        {error && <p className="error">{error}</p>}
        <div className="actions end">
          <button className="btn" disabled={busy} onClick={onClose}>Cancel</button>
          <button className="btn primary" disabled={busy || (quality === "quick" && !model)} onClick={start}>
            {busy ? "Starting…" : "Add Color"}
          </button>
        </div>
      </div>
    </div>
  );
}
