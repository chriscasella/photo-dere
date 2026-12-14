import { useCallback, useEffect, useId, useState } from "react";
import {
  aboutTime,
  aiSettingsApi,
  gigabytes,
  type AiSettings,
  type AiTask,
  type CustomModelInput,
  type PackInfo,
} from "../api";
import { pickFolder, pickModelFile } from "../native";
import { getTheme, setTheme, type ThemeChoice } from "../theme";
import ShareSettings from "./ShareSettings";

interface Props {
  onClose: () => void;
  onChanged: () => void; // AI tools may have become available (or gone away)
  onShareChanged?: () => void; // sharing online was connected, changed or turned off
  focus?: "share"; // open scrolled to this section
}

const ENGINE_ONLY = "engine";
const FACES = "faces";
const PLACES = "places";
const LOCAL = [FACES, PLACES]; // small packs that run on the processor, no engine

/** Settings: currently everything about the optional AI photo tools. */
export default function SettingsDialog({ onClose, onChanged, onShareChanged, focus }: Props) {
  const titleId = useId();
  const [s, setS] = useState<AiSettings | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [confirming, setConfirming] = useState<{ pack: string; variant: string } | null>(null);
  const [variantChoice, setVariantChoice] = useState<Record<string, string>>({});
  const [adding, setAdding] = useState(false);

  const load = useCallback(() => aiSettingsApi.get().then(setS, (e: Error) => setError(e.message)), []);
  useEffect(() => {
    load();
  }, [load]);

  // While something is installing, keep the progress fresh.
  const running = !!s?.task.running;
  useEffect(() => {
    if (!running) return;
    const id = window.setInterval(() => {
      aiSettingsApi.get().then((next) => {
        setS(next);
        if (!next.task.running) onChanged();
      }, () => undefined);
    }, 1000);
    return () => window.clearInterval(id);
  }, [running, onChanged]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      if (confirming) setConfirming(null);
      else if (adding) setAdding(false);
      else onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [confirming, adding, onClose]);

  async function act(fn: () => Promise<AiSettings>) {
    setError(null);
    try {
      setS(await fn());
      onChanged();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  const install = (pack: string, variant: string, folder?: string) => {
    setConfirming(null);
    return act(() => aiSettingsApi.install(pack, variant, folder));
  };

  async function installFromFolder(pack: string, variant: string) {
    const folder = await pickFolder();
    if (folder) await install(pack, variant, folder);
  }

  async function changeLocation() {
    const folder = await pickFolder();
    if (folder) await act(() => aiSettingsApi.setLocation(folder));
  }

  if (!s) {
    return (
      <div className="modal-backdrop">
        <div className="modal settings-dialog" role="dialog" aria-modal="true" aria-labelledby={titleId}>
          <h2 id={titleId}>Settings</h2>
          <AppearanceSection />
          {error ? <p className="error">{error}</p> : <p className="muted">Loading…</p>}
          <ShareSettings onChanged={onShareChanged} />
          <div className="actions end"><button className="btn" onClick={onClose}>Close</button></div>
        </div>
      </div>
    );
  }

  const anyInstalled = s.packs.some((p) => p.installed && p.needs_engine);
  const facesPack = s.packs.find((p) => p.key === FACES);
  const placesPack = s.packs.find((p) => p.key === PLACES);
  const localTask = LOCAL.includes(s.task.pack ?? "");
  const packCard = (pack: PackInfo) => (
    <PackCard
      key={pack.key}
      pack={pack}
      s={s}
      choice={variantChoice[pack.key] ?? pack.installed ?? pack.recommended}
      onChoose={(v) => setVariantChoice((c) => ({ ...c, [pack.key]: v }))}
      onDownload={(v) => setConfirming({ pack: pack.key, variant: v })}
      onFolder={(v) => installFromFolder(pack.key, v)}
      onRemove={() => {
        const keep = pack.key === FACES ? "Names you've already confirmed stay on your photos."
          : pack.key === PLACES ? "Places you've already confirmed stay on your photos."
            : "Versions you already made stay in your archive.";
        if (window.confirm(`Remove the ${pack.title} pack? This frees ${gigabytes(pack.variants.find((v) => v.key === pack.installed)?.disk_bytes ?? 0)}. ${keep}`)) {
          void act(() => aiSettingsApi.remove(pack.key));
        }
      }}
    />
  );
  const done = s.task.done_bytes ?? 0;
  const total = Math.max(1, s.task.total_bytes ?? 1);
  const installProgress = (
    <div className="install-progress" role="status">
      <strong>
        {s.task.source === "folder" ? "Copying" : "Downloading"} {s.task.title}… {gigabytes(done)} of {gigabytes(total)}
      </strong>
      <div className="progress" role="progressbar" aria-label="Install progress"
           aria-valuenow={Math.round((done / total) * 100)} aria-valuemin={0} aria-valuemax={100}>
        <div className="progress-fill" style={{ width: `${(done / total) * 100}%` }} />
      </div>
      <span className="muted">
        {s.task.file} · You can keep using the app. If the download stops, it picks up where it left off.
      </span>
      <div><button className="btn small" onClick={() => aiSettingsApi.cancelInstall().then(load)}>Stop</button></div>
    </div>
  );
  const confirmPack = confirming && confirming.pack !== ENGINE_ONLY ? s.packs.find((p) => p.key === confirming.pack) : null;
  const confirmBytes = confirming
    ? confirming.pack === ENGINE_ONLY
      ? s.engine_bytes
      : confirmPack?.variants.find((v) => v.key === confirming.variant)?.download_bytes ?? 0
    : 0;
  const gpuText = s.gpu.vendor === "none"
    ? "No graphics card that the AI tools can use was found."
    : `${s.gpu.name}${s.gpu.vram_gb ? ` (${s.gpu.vram_gb} GB)` : ""}`;

  return (
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && !confirming && onClose()}>
      <div className="modal settings-dialog" role="dialog" aria-modal="true" aria-labelledby={titleId}>
        <h2 id={titleId}>Settings</h2>

        <AppearanceSection />

        <section className="settings-section">
          <h3>AI Photo Tools</h3>
          <p className="muted">
            Restore, clean up, enhance and colorize photos with a large AI model. It runs entirely on this
            computer: your photos are never uploaded. The model has to be downloaded once.
          </p>
          <dl className="facts">
            <dt>Graphics card</dt>
            <dd>{gpuText}</dd>
            <dt>Memory</dt>
            <dd>{s.ram_gb} GB</dd>
            <dt>Speed</dt>
            <dd>
              {aboutTime(s.models.find((m) => m.id === s.active_model)?.seconds ?? s.estimate_seconds)} per photo
              {s.gpu.vendor === "none" && " — slow without a graphics card, but it works"}
            </dd>
          </dl>

          {s.packs.filter((p) => p.needs_engine).map(packCard)}

          {s.task.running && !localTask && installProgress}
          {!s.task.running && !localTask && s.task.error && <p className="error" role="alert">{s.task.error}</p>}
          {!s.task.running && s.task.finished && !localTask && anyInstalled && (
            <p className="field-hint ok" role="status">
              Installed. Open a photo and choose ✨ Restore or 🎨 Add Color to try it.
            </p>
          )}

          <p className="field-hint muted">
            AI files are kept in <code>{s.ai_dir}</code> ({gigabytes(s.free_bytes)} free).{" "}
            {!anyInstalled && !s.task.running && (
              <button className="btn link" onClick={changeLocation}>Choose a Different Folder…</button>
            )}
          </p>
        </section>

        {(facesPack || placesPack) && (
          <section className="settings-section">
            <h3>Faces and places</h3>
            {facesPack && packCard(facesPack)}
            {placesPack && packCard(placesPack)}
            {s.task.running && localTask && installProgress}
            {!s.task.running && localTask && s.task.error && <p className="error" role="alert">{s.task.error}</p>}
            {!s.task.running && s.task.pack === FACES && s.task.finished && facesPack?.installed && (
              <p className="field-hint ok" role="status">
                Installed. The app is now looking for faces in your photos. Open People to name them.
              </p>
            )}
            {!s.task.running && s.task.pack === PLACES && s.task.finished && placesPack?.installed && (
              <p className="field-hint ok" role="status">
                Installed. The app is now looking at your photos. Open Map, then Places, to see suggestions.
              </p>
            )}
          </section>
        )}

        {s.models.length > 0 && (
          <section className="settings-section">
            <h3>When Adding Color</h3>
            <div className="choice-list" role="radiogroup" aria-label="When adding color">
              {([
                ["faithful", "Keep the real faces (recommended)",
                  "Only the AI's colors are used, laid over your photo's own detail. Faces and every detail stay exactly as they were."],
                ["repaint", "Let the AI repaint the photo",
                  "Often more vivid and polished, but the AI redraws everything, so faces can change slightly."],
              ] as const).map(([key, title, desc]) => (
                <label key={key} className={`choice${s.settings.colorize_mode === key ? " selected" : ""}`}>
                  <input type="radio" name="colorize-mode" aria-label={title}
                         checked={s.settings.colorize_mode === key}
                         onChange={() => act(() => aiSettingsApi.update({ colorize_mode: key }))} />
                  <span><strong>{title}</strong><span className="muted">{desc}</span></span>
                </label>
              ))}
            </div>
          </section>
        )}

        <ShareSettings onChanged={onShareChanged} scrollTo={focus === "share"} />

        <details className="settings-section advanced">
          <summary>Advanced: use your own AI model</summary>
          <p className="muted">
            Any image-editing model that{" "}
            <a href="https://github.com/leejet/stable-diffusion.cpp" target="_blank" rel="noreferrer">stable-diffusion.cpp</a>{" "}
            can run (for example another Qwen-Image-Edit or FLUX Kontext file) can be used for the AI tools.
          </p>
          {!s.engine_ready && !s.task.running && (
            <p className="field-hint warn">
              Your own models need the AI engine ({gigabytes(s.engine_bytes)} download), which also comes with the
              Photo Restoration pack.{" "}
              <button className="btn small" onClick={() => setConfirming({ pack: ENGINE_ONLY, variant: "" })}>
                Download Just the Engine…
              </button>
            </p>
          )}

          {s.models.length > 0 && (
            <>
              <span className="field">Model used by the AI tools</span>
              <div className="choice-list" role="radiogroup" aria-label="Model used by the AI tools">
                {s.models.map((m) => (
                  <label key={m.id} className={`choice${m.id === s.active_model ? " selected" : ""}`}>
                    <input type="radio" name="ai-model" aria-label={m.name} checked={m.id === s.active_model}
                           onChange={() => act(() => aiSettingsApi.update({ active_model: m.id }))} />
                    <span>
                      <strong>{m.name}</strong>
                      <span className="muted">
                        {m.custom ? `${m.steps} steps, guidance ${m.cfg_scale}` : "Photo Restoration pack"}
                        {m.seconds ? ` · last photo took ${aboutTime(m.seconds).replace("about ", "")}` : ""}
                      </span>
                      {m.missing.length > 0 && <span className="error">Missing file: {m.missing[0]}</span>}
                    </span>
                    {m.custom && (
                      <button className="btn small" onClick={(e) => {
                        e.preventDefault();
                        if (window.confirm(`Remove “${m.name}” from the list? The files themselves are not deleted.`)) {
                          void act(() => aiSettingsApi.removeModel(m.id));
                        }
                      }}>Remove</button>
                    )}
                  </label>
                ))}
              </div>
            </>
          )}

          {adding ? (
            <CustomModelForm
              samplers={s.samplers}
              onCancel={() => setAdding(false)}
              onSave={async (model) => {
                const next = await aiSettingsApi.saveModel(model);
                setS(next);
                setAdding(false);
                onChanged();
              }}
            />
          ) : (
            <button className="btn" onClick={() => setAdding(true)}>Add Your Own Model…</button>
          )}

          <PromptEditor s={s} onSave={(prompts) => act(() => aiSettingsApi.update({ prompts }))} />
        </details>

        {error && <p className="error" role="alert">{error}</p>}
        <div className="actions end">
          <button className="btn primary" onClick={onClose}>Done</button>
        </div>

        {confirming && (
          <div className="confirm-overlay" role="alertdialog" aria-modal="true" aria-labelledby={`${titleId}-confirm`}>
            <div className="modal">
              <h2 id={`${titleId}-confirm`}>Download from the Internet?</h2>
              <p>
                This downloads <strong>{gigabytes(confirmBytes)}</strong>
                {confirmPack ? <> for the <strong>{confirmPack.title}</strong> pack</> : " for the AI engine"} from:
              </p>
              <ul>
                {(confirmPack?.sources ?? ["github.com/leejet/stable-diffusion.cpp"]).map((src) => <li key={src}>{src}</li>)}
              </ul>
              <p className="muted">
                {confirmPack && <>License: {confirmPack.license}. </>}
                Saved in {s.ai_dir}. Every file is checked against its published checksum before it is used.
                After the download, the AI tools run entirely on this computer and your photos are never uploaded.
                On a typical home connection this takes {aboutTime(Math.max(60, confirmBytes / 12e6))}.
              </p>
              {confirmBytes > s.free_bytes && (
                <p className="error">There isn't enough free space in that folder ({gigabytes(s.free_bytes)} free).</p>
              )}
              <div className="actions end">
                <button className="btn" onClick={() => setConfirming(null)}>Cancel</button>
                <button className="btn primary" disabled={confirmBytes > s.free_bytes}
                        onClick={() => install(confirming.pack, confirming.variant)}>
                  Download {gigabytes(confirmBytes)}
                </button>
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

function PackCard({ pack, s, choice, onChoose, onDownload, onFolder, onRemove }: {
  pack: PackInfo;
  s: AiSettings;
  choice: string;
  onChoose: (variant: string) => void;
  onDownload: (variant: string) => void;
  onFolder: (variant: string) => void;
  onRemove: () => void;
}) {
  const installed = pack.variants.find((v) => v.key === pack.installed);
  const busy = s.task.running;
  return (
    <div className="pack-card">
      <div className="pack-head">
        <strong>{pack.title}</strong>
        {installed && <span className="pill ok">✓ Installed ({installed.title})</span>}
      </div>
      <p className="muted">{pack.description}</p>
      {installed ? (
        <div className="actions">
          <span className="muted">Uses {gigabytes(installed.disk_bytes)} of disk space.</span>
          <button className="btn small" disabled={busy} onClick={onRemove}>Remove</button>
        </div>
      ) : (
        <>
          {pack.variants.length === 1 ? (
            <p className="muted">Download: {gigabytes(pack.variants[0].disk_bytes)}.</p>
          ) : (
          <div className="choice-list" role="radiogroup" aria-label={`${pack.title} size`}>
            {pack.variants.map((v) => (
              <label key={v.key} className={`choice${v.key === choice ? " selected" : ""}`}>
                <input type="radio" name={`variant-${pack.key}`} aria-label={v.title} checked={v.key === choice}
                       disabled={busy} onChange={() => onChoose(v.key)} />
                <span>
                  <strong>
                    {v.title} — {gigabytes(v.disk_bytes)}
                    {v.key === pack.recommended && <span className="pill">Recommended for this computer</span>}
                  </strong>
                  <span className="muted">{v.description}</span>
                </span>
              </label>
            ))}
          </div>
          )}
          <div className="actions">
            <button className="btn primary" disabled={busy} onClick={() => onDownload(choice)}>Download…</button>
            <button className="btn" disabled={busy} onClick={() => onFolder(choice)}
                    title="Install from a USB drive or folder that already has the pack's files">
              Install from a Folder…
            </button>
          </div>
        </>
      )}
    </div>
  );
}

const EMPTY_MODEL: CustomModelInput = {
  name: "", diffusion_model: "", vae: "", llm: "", llm_vision: "", lora: "",
  model_args: "", steps: 20, cfg_scale: 2.5, flow_shift: 3, sampling_method: "euler", offload: true,
};

function CustomModelForm({ samplers, onSave, onCancel }: {
  samplers: string[];
  onSave: (m: CustomModelInput) => Promise<void>;
  onCancel: () => void;
}) {
  const [m, setM] = useState<CustomModelInput>(EMPTY_MODEL);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set = <K extends keyof CustomModelInput>(k: K, v: CustomModelInput[K]) => setM((x) => ({ ...x, [k]: v }));

  const fileRow = (key: "diffusion_model" | "vae" | "llm" | "llm_vision" | "lora", label: string, hint: string) => (
    <label className="field file-row">
      <span>{label}</span>
      <span className="file-pick">
        <input value={m[key] ?? ""} onChange={(e) => set(key, e.target.value)} placeholder={hint} aria-label={label} />
        <button type="button" className="btn small" onClick={async () => {
          const f = await pickModelFile();
          if (f) set(key, f);
        }}>Choose…</button>
      </span>
    </label>
  );

  async function save() {
    setBusy(true);
    setError(null);
    try {
      await onSave(m);
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  }

  return (
    <div className="custom-model-form">
      <label className="field">
        <span>Name</span>
        <input value={m.name} onChange={(e) => set("name", e.target.value)} placeholder="e.g. FLUX Kontext" aria-label="Name" />
      </label>
      {fileRow("diffusion_model", "Model file", "the main .gguf or .safetensors file")}
      {fileRow("vae", "VAE file", "required")}
      {fileRow("llm", "Text encoder", "optional, e.g. Qwen2.5-VL for Qwen models")}
      {fileRow("llm_vision", "Vision encoder", "optional (mmproj file)")}
      {fileRow("lora", "LoRA", "optional, e.g. a few-step Lightning LoRA")}
      <div className="form-grid">
        <label className="field"><span>Steps</span>
          <input type="number" min={1} max={150} value={m.steps ?? 20} onChange={(e) => set("steps", Number(e.target.value))} /></label>
        <label className="field"><span>Guidance</span>
          <input type="number" min={0} max={30} step={0.1} value={m.cfg_scale ?? 2.5} onChange={(e) => set("cfg_scale", Number(e.target.value))} /></label>
        <label className="field"><span>Flow shift</span>
          <input type="number" step={0.1} value={m.flow_shift ?? ""} placeholder="auto"
                 onChange={(e) => set("flow_shift", e.target.value === "" ? null : Number(e.target.value))} /></label>
        <label className="field"><span>Sampler</span>
          <select value={m.sampling_method} onChange={(e) => set("sampling_method", e.target.value)}>
            {samplers.map((x) => <option key={x}>{x}</option>)}
          </select></label>
      </div>
      <label className="field">
        <span>Model arguments</span>
        <input value={m.model_args ?? ""} onChange={(e) => set("model_args", e.target.value)}
               placeholder="optional, e.g. qwen_image_zero_cond_t=true" aria-label="Model arguments" />
      </label>
      <label className="check">
        <input type="checkbox" checked={m.offload ?? true} onChange={(e) => set("offload", e.target.checked)} />
        Keep the model in memory and move it to the graphics card in parts (needed unless the card has lots of memory)
      </label>
      {error && <p className="error" role="alert">{error}</p>}
      <div className="actions end">
        <button className="btn" disabled={busy} onClick={onCancel}>Cancel</button>
        <button className="btn primary" disabled={busy} onClick={save}>{busy ? "Checking…" : "Save Model"}</button>
      </div>
    </div>
  );
}

function PromptEditor({ s, onSave }: { s: AiSettings; onSave: (p: Partial<Record<AiTask, string>>) => Promise<void> }) {
  const tasks = Object.keys(s.default_prompts) as AiTask[];
  const [drafts, setDrafts] = useState<Record<string, string>>(() =>
    Object.fromEntries(tasks.map((t) => [t, s.settings.prompts[t] ?? s.default_prompts[t]])));
  const changed = tasks.some((t) => drafts[t] !== (s.settings.prompts[t] ?? s.default_prompts[t]));
  return (
    <div className="prompt-editor">
      <span className="field">Instructions given to the model</span>
      <p className="muted">What each tool asks the model to do. Changing these can improve results with your own model.</p>
      {tasks.map((t) => (
        <label key={t} className="field">
          <span>
            {s.task_titles[t]}
            {drafts[t] !== s.default_prompts[t] && (
              <button type="button" className="btn link" onClick={() => setDrafts((d) => ({ ...d, [t]: s.default_prompts[t] }))}>
                {" "}Reset
              </button>
            )}
          </span>
          <textarea rows={3} value={drafts[t]} aria-label={`Instructions for ${s.task_titles[t]}`}
                    onChange={(e) => setDrafts((d) => ({ ...d, [t]: e.target.value }))} />
        </label>
      ))}
      <button className="btn" disabled={!changed} onClick={() => onSave(drafts)}>Save Instructions</button>
    </div>
  );
}

const THEMES: { key: ThemeChoice; label: string; hint: string }[] = [
  { key: "light", label: "Light", hint: "Dark text on a light background" },
  { key: "dark", label: "Dark", hint: "Light text on a dark background, easier on the eyes at night" },
  { key: "system", label: "Match Windows", hint: "Follows the light or dark setting in Windows" },
];

function AppearanceSection() {
  const [theme, setChoice] = useState<ThemeChoice>(getTheme);
  const choose = (t: ThemeChoice) => {
    setTheme(t);
    setChoice(t);
  };
  return (
    <section className="settings-section">
      <h3>Appearance</h3>
      <div className="theme-picker" role="radiogroup" aria-label="Appearance">
        {THEMES.map((t) => (
          <label key={t.key} className={`theme-option${theme === t.key ? " selected" : ""}`} title={t.hint}>
            <input type="radio" name="appearance" checked={theme === t.key} onChange={() => choose(t.key)} />
            <span className={`theme-swatch ${t.key}`} aria-hidden="true"><i /><i /><i /></span>
            <span>{t.label}</span>
          </label>
        ))}
      </div>
    </section>
  );
}
