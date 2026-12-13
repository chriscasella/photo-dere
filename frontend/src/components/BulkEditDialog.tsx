import { useEffect, useId, useRef, useState } from "react";
import type { BulkEdit, Facets, MapPoint } from "../api";
import DateField from "./DateField";
import PlaceSearch, { placeName } from "./PlaceSearch";
import TagInput from "./TagInput";

export type BulkFocus = "people" | "tags" | "date" | "place" | "all";

interface Props {
  count: number;
  facets: Facets | null;
  focus: BulkFocus; // one change from the selection bar, or everything
  onApply: (edit: Omit<BulkEdit, "ids">) => Promise<void>;
  onClose: () => void;
}

const TITLES: Record<BulkFocus, string> = {
  people: "Add people to",
  tags: "Add tags to",
  date: "Set the date of",
  place: "Set the place of",
  all: "Edit",
};

export default function BulkEditDialog({ count, facets, focus, onApply, onClose }: Props) {
  const [dateText, setDateText] = useState("");
  const [location, setLocation] = useState("");
  const [place, setPlace] = useState<MapPoint | null>(null);
  const [people, setPeople] = useState<string[]>([]);
  const [tags, setTags] = useState<string[]>([]);
  const [needs, setNeeds] = useState<"keep" | "set" | "clear">("keep");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const ids = { date: useId(), needs: useId() };
  const bodyRef = useRef<HTMLDivElement>(null);
  const shows = (f: BulkFocus) => focus === "all" || focus === f;

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && !busy && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [busy, onClose]);

  useEffect(() => {
    bodyRef.current?.querySelector<HTMLInputElement>("input, select")?.focus();
  }, []);

  const nothing = !dateText.trim() && !location.trim() && !people.length && !tags.length && needs === "keep";
  const photos = `${count.toLocaleString()} ${count === 1 ? "photo" : "photos"}`;

  async function apply() {
    setBusy(true);
    setError(null);
    try {
      await onApply({
        set: {
          ...(dateText.trim() ? { date_text: dateText } : {}),
          ...(location.trim() ? { location: location.trim() } : {}),
          ...(location.trim() && place ? { place } : {}),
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
        <h2 id="bulk-title">{TITLES[focus]} {photos}</h2>
        {focus === "all" && <p className="muted">Fill in only what you want to change. Empty boxes leave the photos as they are.</p>}

        <div ref={bodyRef}>
          {shows("people") && (
            <>
              <span className="field">People in {count === 1 ? "this photo" : "all of them"}</span>
              <TagInput
                label="People to add"
                values={people}
                onChange={setPeople}
                suggestions={facets?.people.map((p) => p.name) ?? []}
                placeholder="Type a name, then press Enter"
              />
            </>
          )}

          {shows("tags") && (
            <>
              <span className="field">Tags to add</span>
              <TagInput
                label="Tags to add"
                values={tags}
                onChange={setTags}
                suggestions={facets?.tags.map((t) => t.name) ?? []}
                placeholder="e.g. wedding"
              />
            </>
          )}

          {shows("date") && (
            <>
              <label className="field" htmlFor={ids.date}>When were they taken?</label>
              <DateField id={ids.date} value={dateText} onChange={setDateText} />
            </>
          )}

          {shows("place") && (
            <div className="bulk-place">
              <PlaceSearch
                label="Where were they taken?"
                value={location}
                placeholder="Search for a town, state or country"
                onChange={(text) => { setLocation(text); setPlace(null); }}
                onPick={(p) => { setLocation(placeName(p)); setPlace({ lat: p.lat, lon: p.lon, precision: p.precision }); }}
                onPickUsed={(name, point) => { setLocation(name); setPlace(point); }}
              />
              <p className="field-hint muted">
                {place
                  ? "They'll be shown at this place on the map."
                  : location.trim()
                    ? "Pick a place from the list to put them on the map, or keep your own words."
                    : "Choose a place from the list to put them on the map."}
              </p>
            </div>
          )}

          {focus === "all" && (
            <>
              <label className="field" htmlFor={ids.needs}>“Needs more info” mark</label>
              <select id={ids.needs} value={needs} onChange={(e) => setNeeds(e.target.value as typeof needs)}>
                <option value="keep">Leave as it is</option>
                <option value="set">Mark all as needing more info</option>
                <option value="clear">Remove the mark from all</option>
              </select>
            </>
          )}
        </div>

        {error && <p className="error">{error}</p>}

        <div className="actions end">
          <button className="btn" disabled={busy} onClick={onClose}>Cancel</button>
          <button className="btn primary" disabled={busy || nothing} onClick={apply}>
            {busy ? "Saving…" : `Apply to ${photos}`}
          </button>
        </div>
      </div>
    </div>
  );
}
