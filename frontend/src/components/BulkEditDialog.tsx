import { useEffect, useId, useState } from "react";
import type { BulkEdit, Facets } from "../api";
import DateField from "./DateField";
import TagInput from "./TagInput";

interface Props {
  count: number;
  facets: Facets | null;
  onApply: (edit: Omit<BulkEdit, "ids">) => Promise<void>;
  onClose: () => void;
}

export default function BulkEditDialog({ count, facets, onApply, onClose }: Props) {
  const [dateText, setDateText] = useState("");
  const [location, setLocation] = useState("");
  const [people, setPeople] = useState<string[]>([]);
  const [tags, setTags] = useState<string[]>([]);
  const [needs, setNeeds] = useState<"keep" | "set" | "clear">("keep");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const ids = { date: useId(), place: useId(), places: useId(), needs: useId() };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && !busy && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [busy, onClose]);

  const nothing = !dateText.trim() && !location.trim() && !people.length && !tags.length && needs === "keep";

  async function apply() {
    setBusy(true);
    setError(null);
    try {
      await onApply({
        set: {
          ...(dateText.trim() ? { date_text: dateText } : {}),
          ...(location.trim() ? { location } : {}),
          ...(needs !== "keep" ? { needs_info: needs === "set" } : {}),
        },
        add_people: people,
        add_tags: tags,
      });
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  }

  return (
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && !busy && onClose()}>
      <div className="modal" role="dialog" aria-modal="true" aria-labelledby="bulk-title">
        <h2 id="bulk-title">Edit {count.toLocaleString()} {count === 1 ? "photo" : "photos"} at once</h2>
        <p className="muted">Fill in only what you want to change. Empty boxes leave the photos as they are.</p>

        <label className="field" htmlFor={ids.date}>Set the date to</label>
        <DateField id={ids.date} value={dateText} onChange={setDateText} />

        <label className="field" htmlFor={ids.place}>Set the place to</label>
        <input
          id={ids.place}
          type="text"
          value={location}
          list={ids.places}
          placeholder="e.g. The lake house"
          onChange={(e) => setLocation(e.target.value)}
        />
        <datalist id={ids.places}>
          {facets?.places.map((p) => <option key={p.name} value={p.name} />)}
        </datalist>

        <span className="field">Add these people</span>
        <TagInput
          label="People to add"
          values={people}
          onChange={setPeople}
          suggestions={facets?.people.map((p) => p.name) ?? []}
          placeholder="Type a name, then press Enter"
        />

        <span className="field">Add these tags</span>
        <TagInput
          label="Tags to add"
          values={tags}
          onChange={setTags}
          suggestions={facets?.tags.map((t) => t.name) ?? []}
          placeholder="e.g. wedding"
        />

        <label className="field" htmlFor={ids.needs}>“Needs more info” mark</label>
        <select id={ids.needs} value={needs} onChange={(e) => setNeeds(e.target.value as typeof needs)}>
          <option value="keep">Leave as it is</option>
          <option value="set">Mark all as needing more info</option>
          <option value="clear">Remove the mark from all</option>
        </select>

        {error && <p className="error">{error}</p>}

        <div className="actions end">
          <button className="btn" disabled={busy} onClick={onClose}>Cancel</button>
          <button className="btn primary" disabled={busy || nothing} onClick={apply}>
            {busy ? "Saving…" : `Apply to ${count.toLocaleString()} ${count === 1 ? "Photo" : "Photos"}`}
          </button>
        </div>
      </div>
    </div>
  );
}
