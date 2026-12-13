import { useEffect, useId, useState } from "react";
import { Check } from "lucide-react";
import {
  placesApi, placeWhy, thumbUrl,
  type KnownPlace, type MapPoint, type PhotoRef, type PlaceGroup, type PlacePhoto, type PlaceWhy,
} from "../api";
import PlaceSearch, { placeName } from "./PlaceSearch";

export type PlaceReviewTarget =
  | { kind: "place"; key: string }
  | { kind: "group"; group: PlaceGroup };

interface Props {
  target: PlaceReviewTarget;
  known: KnownPlace[]; // places already used, offered when naming a group
  onClose: () => void;
  onPlaced: (summary: string) => void;
}

const SHORT: Record<PlaceWhy["kind"], string> = { copy: "A copy", day: "Same day", folder: "Same folder", look: "Looks alike" };
const photos = (n: number) => `${n.toLocaleString()} ${n === 1 ? "photo" : "photos"}`;

/** Confirm where a set of photos was taken: everything ticked gets the place,
 *  and suggested photos left unticked aren't suggested there again. */
export default function PlaceReview({ target, known, onClose, onPlaced }: Props) {
  const titleId = useId();
  const [place, setPlace] = useState<KnownPlace | null>(null);
  const [likely, setLikely] = useState<(PhotoRef & { why?: PlaceWhy })[]>(target.kind === "group" ? target.group.photos : []);
  const [maybe, setMaybe] = useState<PlacePhoto[]>([]);
  const [ticked, setTicked] = useState<Set<number>>(
    () => new Set(target.kind === "group" ? target.group.photos.map((p) => p.id) : []),
  );
  const [name, setName] = useState("");
  const [point, setPoint] = useState<MapPoint | null>(null);
  const [loading, setLoading] = useState(target.kind === "place");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (target.kind !== "place") return;
    placesApi.suggestions(target.key).then(
      (s) => {
        setPlace(s.place);
        setLikely(s.likely);
        setMaybe(s.maybe);
        setTicked(new Set(s.likely.map((p) => p.id)));
        setName(s.place.name);
        setLoading(false);
      },
      (e: Error) => {
        setError(e.message);
        setLoading(false);
      },
    );
  }, [target]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && !busy && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [busy, onClose]);

  const toggle = (id: number) =>
    setTicked((s) => {
      const next = new Set(s);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const chosen = ticked.size;
  const where = name.trim();

  async function confirm() {
    if (!where) {
      setError("Type where these were taken first.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      // Unticked suggestions weren't taken there; unticked "less sure" ones are just left alone.
      const rejected = target.kind === "place" ? likely.filter((p) => !ticked.has(p.id)).map((p) => p.id) : [];
      await placesApi.apply([...ticked], where, point, rejected, target.kind === "place" ? target.key : null);
      onPlaced(chosen ? `Added ${where} to ${photos(chosen)}.` : "");
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  }

  const grid = (list: (PhotoRef & { why?: PlaceWhy })[], label: string) => (
    <div className="place-grid" role="group" aria-label={label}>
      {list.map((p) => {
        const on = ticked.has(p.id);
        const reason = p.why && place ? placeWhy(p.why, place.name) : undefined;
        return (
          <button key={p.id} type="button" className={`place-pick${on ? " on" : ""}`} aria-pressed={on}
                  onClick={() => toggle(p.id)} title={reason}>
            <img src={thumbUrl(p)} alt="" loading="lazy" />
            <span className="face-tick" aria-hidden="true">{on && <Check size={16} strokeWidth={3} />}</span>
            {p.why && <span className="place-why">{SHORT[p.why.kind]}</span>}
          </button>
        );
      })}
    </div>
  );

  const placeTitle = place?.name ?? "";
  const empty = !loading && target.kind === "place" && likely.length === 0 && maybe.length === 0;
  const others = known.filter((k) => k.name.toLowerCase() !== where.toLowerCase()).slice(0, 8);

  return (
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && !busy && onClose()}>
      <div className="modal face-review" role="dialog" aria-modal="true" aria-labelledby={titleId}>
        <h2 id={titleId}>{loading ? "Looking…" : target.kind === "place" ? `Taken at ${placeTitle}?` : "Where is this?"}</h2>
        {loading ? (
          <p className="muted">Finding photos that might be from there…</p>
        ) : empty ? (
          <p className="lead">No more photos seem to be from {placeTitle} right now.</p>
        ) : (
          <>
            <p className="muted">
              {target.kind === "place"
                ? `These photos might have been taken at ${placeTitle}. Hold the pointer over one to see why. Untick any that weren't, and they won't be suggested again.`
                : "These photos seem to be from the same place. Type where, untick any that aren't, and confirm."}
            </p>
            {target.kind === "group" && (
              <div className="field">
                <PlaceSearch
                  label="Where were they taken?"
                  value={name}
                  autoFocus
                  placeholder="e.g. Grandma's house, or a town"
                  onChange={(t) => {
                    setName(t);
                    setPoint(null);
                  }}
                  onPick={(p) => {
                    setName(placeName(p));
                    setPoint({ lat: p.lat, lon: p.lon, precision: p.precision });
                  }}
                  onPickUsed={(n, p) => {
                    setName(n);
                    setPoint(p);
                  }}
                />
                {others.length > 0 && (
                  <div className="place-quick" aria-label="Places you've used">
                    {others.map((k) => (
                      <button key={k.key} type="button" className="btn small" onClick={() => {
                        setName(k.name);
                        setPoint(null);
                      }}>{k.name}</button>
                    ))}
                  </div>
                )}
              </div>
            )}
            <div className="face-scroll">
              {grid(likely, "Suggested photos")}
              {maybe.length > 0 && (
                <>
                  <h3 className="face-subhead">Less sure</h3>
                  <p className="muted small">These might be from {placeTitle} too. Click the ones that are.</p>
                  {grid(maybe, "Less likely photos")}
                </>
              )}
            </div>
          </>
        )}
        {error && <p className="error">{error}</p>}
        <div className="actions end">
          <button className="btn" disabled={busy} onClick={onClose}>{empty ? "Close" : "Cancel"}</button>
          {!loading && !empty && (
            <button className="btn primary" disabled={busy || (chosen === 0 && target.kind === "group")} onClick={() => void confirm()}>
              {busy ? "Saving…" : chosen === 0 ? "None of these were taken there"
                : `${target.kind === "group" ? "Add to" : "Confirm"} ${photos(chosen)}`}
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
