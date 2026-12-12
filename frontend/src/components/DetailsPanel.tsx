import { useCallback, useEffect, useId, useRef, useState } from "react";
import { CalendarDays, Check } from "lucide-react";
import { api, type Facets, type PhotoDetail, type PhotoUpdate } from "../api";
import DateField from "./DateField";
import FacesStrip from "./FacesStrip";
import PlaceField from "./PlaceField";
import PlaceHint from "./PlaceHint";
import TagInput from "./TagInput";

interface Props {
  photoId: number;
  position: string; // "Photo 3 of 25"
  facets: Facets | null;
  reloadKey: number;
  onSaved: (detail: PhotoDetail) => void;
}

type TextField = "title" | "description" | "date_text" | "date_source";
const TEXT_FIELDS: TextField[] = ["title", "description", "date_text", "date_source"];

/** The photo's details, laid out like a caption. Text saves when you leave the
 *  box (or move to another photo); everything else saves at once. */
export default function DetailsPanel({ photoId, position, facets, reloadKey, onSaved }: Props) {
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
  const ids = { title: useId(), date: useId(), source: useId(), story: useId() };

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
            const sent = changes[key];
            if (key === "place" || JSON.stringify(f[key as keyof PhotoDetail]) === JSON.stringify(sent)) {
              (next as Record<string, unknown>)[key] = detail[key as keyof PhotoDetail];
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
    return (
      <aside className="details" aria-label="Photo details">
        {error ? <p className="error">{error}</p> : <p className="muted">Loading…</p>}
      </aside>
    );
  }

  const set = <K extends keyof PhotoDetail>(key: K, value: PhotoDetail[K]) =>
    setForm((f) => (f ? { ...f, [key]: value } : f));
  const enterCommits = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Enter") e.currentTarget.blur();
  };

  return (
    <aside className="details" aria-label="Photo details">
      <div>
        <div className="status" aria-live="polite">
          {status === "saving" && <span>Saving…</span>}
          {status === "saved" && <span className="ok"><Check size={14} strokeWidth={3} aria-hidden="true" /> Saved</span>}
          {status === "error" && error && <span className="bad">{error}</span>}
          {status !== "error" && <span>{status !== "idle" ? "· " : ""}{position}</span>}
        </div>
        <label className="visually-hidden" htmlFor={ids.title}>Title</label>
        <input
          id={ids.title}
          className="title-input"
          type="text"
          value={form.title}
          placeholder="Add a title"
          onChange={(e) => set("title", e.target.value)}
          onBlur={flush}
          onKeyDown={enterCommits}
        />
      </div>

      <section>
        <h3><label htmlFor={ids.date}>When</label></h3>
        <div className="row-field">
          <CalendarDays size={20} aria-hidden="true" />
          <div>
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
            <label className="visually-hidden" htmlFor={ids.source}>How do you know the date?</label>
            <input
              id={ids.source}
              type="text"
              value={form.date_source}
              placeholder="How do you know? e.g. written on the back"
              onChange={(e) => set("date_source", e.target.value)}
              onBlur={flush}
              onKeyDown={enterCommits}
              style={{ fontSize: "0.9rem", minHeight: 38 }}
            />
          </div>
        </div>
      </section>

      <section>
        <h3>Where</h3>
        <PlaceHint
          photoId={form.id}
          unplaced={!saved?.location.trim() && !saved?.place}
          onAccept={(name, point) => {
            setForm((f) => (f ? { ...f, location: name } : f));
            void save(form.id, point ? { location: name, place: point } : { location: name });
          }}
        />
        <PlaceField
          location={form.location}
          place={form.place}
          onSave={(changes) => {
            setForm((f) => (f ? { ...f, ...(changes.location !== undefined ? { location: changes.location } : {}) } : f));
            void save(form.id, changes);
          }}
        />
      </section>

      <section>
        <h3>People</h3>
        <FacesStrip
          photoId={form.id}
          people={form.people}
          names={facets?.people.map((p) => p.name) ?? []}
          onPeopleChanged={() => {
            const id = form.id;
            api.photo(id).then((detail) => {
              onSavedRef.current(detail);
              if (savedRef.current?.id !== id) return;
              setSaved((s) => (s ? { ...s, people: detail.people } : s));
              setForm((f) => (f && f.id === id ? { ...f, people: detail.people } : f));
            }, () => undefined);
          }}
        />
        <TagInput
          label="People in this photo"
          values={form.people}
          suggestions={facets?.people.map((p) => p.name) ?? []}
          placeholder="Add a person"
          onChange={(people) => {
            set("people", people);
            void save(form.id, { people });
          }}
        />
      </section>

      <section>
        <h3><label htmlFor={ids.story}>The story</label></h3>
        <textarea
          id={ids.story}
          rows={3}
          value={form.description}
          placeholder="What's happening here? Who took it? Any memories it brings back…"
          onChange={(e) => set("description", e.target.value)}
          onBlur={flush}
        />
      </section>

      <section>
        <h3>Tags</h3>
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
      </section>

      <label className="check">
        <input
          type="checkbox"
          checked={form.needs_info}
          onChange={(e) => {
            set("needs_info", e.target.checked);
            void save(form.id, { needs_info: e.target.checked });
          }}
        />
        <span>Needs more info: ask family about this one</span>
      </label>

      <details className="file-info">
        <summary>File details</summary>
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
