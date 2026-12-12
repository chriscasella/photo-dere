import { useEffect, useId, useState } from "react";
import { aiApi, type AiModel } from "../api";

interface Props {
  photoId: number;
  base: number;
  models: AiModel[];
  device: string;
  initialModel?: string;
  initialStrength?: number;
  onStart: (model: string, strength: number) => Promise<void>;
  onClose: () => void;
}

const STRENGTHS = [
  { value: 0.6, label: "Soft" },
  { value: 1.0, label: "Normal" },
  { value: 1.3, label: "Strong" },
];

export default function ColorizeDialog({ photoId, base, models, device, initialModel, initialStrength, onStart, onClose }: Props) {
  const ids = { title: useId(), strength: useId() };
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
      await onStart(model, strength);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setBusy(false);
    }
  }

  return (
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && !busy && onClose()}>
      <div className="modal colorize-dialog" role="dialog" aria-modal="true" aria-labelledby={ids.title}>
        <h2 id={ids.title}>Add Colour with AI</h2>
        <p className="muted">
          The computer guesses colours from what it recognises, like skies, skin, grass and wood. The guesses are
          often convincing but can be wrong: a dress that was blue may come out red. The new picture is saved as a
          separate version marked <em className="ai-badge">AI</em>, and your original scan is never changed.
        </p>
        {monochrome === false && (
          <p className="field-hint warn" role="note">
            This photo already has colour. Colorizing replaces its colours with new guesses. This works best for
            black-and-white and sepia photos.
          </p>
        )}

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

        <span className="field" id={ids.strength}>How strong should the colours be?</span>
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

        <p className="field-hint muted">Runs on this computer's {device}. Nothing is sent over the internet.</p>
        {error && <p className="error">{error}</p>}
        <div className="actions end">
          <button className="btn" disabled={busy} onClick={onClose}>Cancel</button>
          <button className="btn primary" disabled={busy || !model} onClick={start}>
            {busy ? "Starting…" : "Add Colour"}
          </button>
        </div>
      </div>
    </div>
  );
}
