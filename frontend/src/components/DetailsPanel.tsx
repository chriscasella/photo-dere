import { useCallback, useEffect, useId, useRef, useState } from "react";
import { api, type Facets, type PhotoDetail, type PhotoUpdate } from "../api";
import DateField from "./DateField";
import TagInput from "./TagInput";

interface Props {
  photoId: number;
  facets: Facets | null;
  reloadKey: number;
  onSaved: (detail: PhotoDetail) => void;
}

type TextField = "title" | "description" | "location" | "date_text" | "date_source";
const TEXT_FIELDS: TextField[] = ["title", "description", "location", "date_text", "date_source"];

/** Photo details form. Text fields save when you leave them (or move to
 *  another photo); people, tags and the checkbox save immediately. */
export default function DetailsPanel({ photoId, facets, reloadKey, onSaved }: Props) {
  const [saved, setSaved] = useState<PhotoDetail | null>(null);
  const [form, setForm] = useState<PhotoDetail | null>(null);
  const [status, setStatus] = useState<"idle" | "saving" | "saved" | "error">("idle");
  const [error, setError] = useState<string | null>(null);
  const [dateError, setDateError] = useState<string | null>(null);
  const formRef = useRef(form);
  const savedRef = useRef(saved);
  const onSavedRef = useRef(onSaved);
  formRef.current = form;
  savedRef.current = saved;
  onSavedRef.current = onSaved;
  const ids = { title: useId(), date: useId(), source: useId(), place: useId(), story: useId(), places: useId() };

  // Saves run strictly one after another, so a quick second edit can never
  // be overwritten by a slower first one.
  const queue = useRef<Promise<void>>(Promise.resolve());

  const save = useCallback((id: number, changes: PhotoUpdate) => {
    if (Object.keys(changes).length === 0) return Promise.resolve();
    setStatus("saving");
    setError(null);
    const run = async () => {
      try {
        const detail = await api.updatePhoto(id, changes);
        onSavedRef.current(detail);
        if (savedRef.current?.id !== id) return; // moved on to another photo meanwhile
        setSaved(detail);
        // Show normalized values (e.g. "summer 1965" -> "Summer 1965"), but only
        // for fields the user hasn't changed again since this save was sent.
        setForm((f) => {
          if (!f || f.id !== id) return f;
          const next = { ...f };
          for (const key of Object.keys(changes) as (keyof PhotoUpdate)[]) {
            if (JSON.stringify(f[key]) === JSON.stringify(changes[key])) {
              (next as Record<string, unknown>)[key] = detail[key];
            }
          }
          next.date_description = detail.date_description;
          return next;
        });
        if ("date_text" in changes) setDateError(null);
        setStatus("saved");
      } catch (e) {
        const message = (e as Error).message;
        if ("date_text" in changes) setDateError(message);
        else setError(message);
        setStatus("error");
      }
    };
    queue.current = queue.current.then(run);
    return queue.current;
  }, []);

  const flush = useCallback(() => {
    const f = formRef.current;
    const s = savedRef.current;
    if (!f || !s || f.id !== s.id) return;
    const changes: PhotoUpdate = {};
    for (const key of TEXT_FIELDS) {
      if (f[key] !== s[key]) changes[key] = f[key];
    }
    void save(f.id, changes);
  }, [save]);

  useEffect(() => {
    let cancelled = false;
    setStatus("idle");
    setError(null);
    setDateError(null);
    api.photo(photoId).then(
      (d) => {
        if (cancelled) return;
        setSaved(d);
        setForm(d);
      },
      (e: Error) => !cancelled && setError(e.message),
    );
    return () => {
      cancelled = true;
      flush(); // save anything typed before moving to another photo or closing
    };
  }, [photoId, reloadKey, flush]);

  if (!form) {
    return <aside className="details">{error ? <p className="error">{error}</p> : <p className="muted">Loading…</p>}</aside>;
  }

  const set = <K extends keyof PhotoDetail>(key: K, value: PhotoDetail[K]) =>
    setForm((f) => (f ? { ...f, [key]: value } : f));
  const enterCommits = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Enter") e.currentTarget.blur();
  };

  return (
    <aside className="details" aria-label="Photo details">
      <div className="details-status" aria-live="polite">
        {status === "saving" && <span className="muted">Saving…</span>}
        {status === "saved" && <span className="ok">✓ Saved</span>}
        {status === "error" && error && <span className="bad">{error}</span>}
      </div>

      <label className="field" htmlFor={ids.title}>Title</label>
      <input
        id={ids.title}
        type="text"
        value={form.title}
        placeholder="e.g. Grandpa's first car"
        onChange={(e) => set("title", e.target.value)}
        onBlur={flush}
        onKeyDown={enterCommits}
      />

      <label className="field" htmlFor={ids.date}>When was it taken?</label>
      <DateField
        id={ids.date}
        value={form.date_text}
        onChange={(v) => {
          set("date_text", v);
          setDateError(null);
        }}
        onCommit={flush}
        error={dateError}
      />

      <label className="field sub" htmlFor={ids.source}>How do you know the date? (optional)</label>
      <input
        id={ids.source}
        type="text"
        value={form.date_source}
        placeholder="e.g. written on the back, Aunt Mary remembers"
        onChange={(e) => set("date_source", e.target.value)}
        onBlur={flush}
        onKeyDown={enterCommits}
      />

      <label className="field" htmlFor={ids.place}>Where?</label>
      <input
        id={ids.place}
        type="text"
        value={form.location}
        list={ids.places}
        placeholder="e.g. The lake house, Cleveland"
        onChange={(e) => set("location", e.target.value)}
        onBlur={flush}
        onKeyDown={enterCommits}
      />
      <datalist id={ids.places}>
        {facets?.places.map((p) => <option key={p.name} value={p.name} />)}
      </datalist>

      <span className="field">Who's in this photo?</span>
      <TagInput
        label="People in this photo"
        values={form.people}
        suggestions={facets?.people.map((p) => p.name) ?? []}
        placeholder="Type a name, then press Enter"
        onChange={(people) => {
          set("people", people);
          void save(form.id, { people });
        }}
      />

      <label className="field" htmlFor={ids.story}>The story</label>
      <textarea
        id={ids.story}
        rows={7}
        value={form.description}
        placeholder="What's happening here? Who took it? Any memories it brings back…"
        onChange={(e) => set("description", e.target.value)}
        onBlur={flush}
      />

      <span className="field">Tags</span>
      <TagInput
        label="Tags"
        values={form.tags}
        suggestions={facets?.tags.map((t) => t.name) ?? []}
        placeholder="e.g. wedding, Christmas, the farm"
        onChange={(tags) => {
          set("tags", tags);
          void save(form.id, { tags });
        }}
      />

      <label className="check">
        <input
          type="checkbox"
          checked={form.needs_info}
          onChange={(e) => {
            set("needs_info", e.target.checked);
            void save(form.id, { needs_info: e.target.checked });
          }}
        />
        <span>Needs more info — ask family about this one</span>
      </label>

      <details className="file-info">
        <summary>File information</summary>
        <dl>
          <dt>Original file name</dt>
          <dd>{form.original_filename}</dd>
          <dt>Came from folder</dt>
          <dd>{form.source_folder}</dd>
          {form.width && form.height && (
            <>
              <dt>Size</dt>
              <dd>
                {form.width.toLocaleString()} × {form.height.toLocaleString()} pixels
              </dd>
            </>
          )}
          <dt>Added to archive</dt>
          <dd>{new Date(form.imported_at).toLocaleString()}</dd>
        </dl>
      </details>
    </aside>
  );
}
