import { useEffect, useId, useMemo, useRef, useState } from "react";
import { History, MapPin } from "lucide-react";
import { mapApi, placesApi, type MapPoint, type PlaceResult, type UsedPlace } from "../api";

interface Props {
  value: string;
  onChange: (text: string) => void;
  onPick: (place: PlaceResult) => void;
  /** Offer places already written on photos first; picking one gives its name and usual spot. */
  onPickUsed?: (name: string, point: MapPoint | null) => void;
  onCommit?: () => void; // left the box without picking from the list
  label: string;
  placeholder?: string;
  extra?: { label: string; onChoose: () => void }; // e.g. "Pick the spot on the map instead"
  autoFocus?: boolean;
}

const KIND: Record<PlaceResult["kind"], string> = { town: "Town", region: "State or region", country: "Country" };
const MAX_USED = 5;

/** How a picked place is written on the photo: "Cleveland, Ohio" or "Ohio, United States". */
export function placeName(p: PlaceResult): string {
  if (p.kind === "country") return p.name;
  const within = p.kind === "town" ? p.region || p.country : p.country;
  return within && within !== p.name ? `${p.name}, ${within}` : p.name;
}

/** Used places whose name, or any word in it, starts with what was typed; whole-name matches first. */
export function matchUsed(typed: string, used: UsedPlace[]): UsedPlace[] {
  const q = typed.trim().toLowerCase();
  if (!q) return [];
  const starts: UsedPlace[] = [];
  const words: UsedPlace[] = [];
  for (const u of used) {
    const lower = u.name.toLowerCase();
    if (lower.startsWith(q)) starts.push(u);
    else if (lower.split(/[\s,\-'.()]+/).some((w) => w.startsWith(q))) words.push(u);
  }
  return [...starts, ...words].slice(0, MAX_USED);
}

/** A search box for places: places used before, then the place list bundled with the app. */
export default function PlaceSearch({ value, onChange, onPick, onPickUsed, onCommit, label, placeholder, extra, autoFocus }: Props) {
  const listId = useId();
  const [results, setResults] = useState<PlaceResult[]>([]);
  const [used, setUsed] = useState<UsedPlace[]>([]);
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const [typed, setTyped] = useState(false); // only search after the person types, not for a saved value
  const picking = useRef(false);
  const offerUsed = !!onPickUsed;

  // Fetched on focus, so a place just written on another photo is offered here too.
  const loadUsed = () => {
    if (offerUsed) placesApi.used().then((r) => setUsed(r.places), () => undefined);
  };
  useEffect(() => {
    if (autoFocus) loadUsed();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (!typed || value.trim().length < 2) {
      setResults([]);
      return;
    }
    let cancelled = false;
    const timer = window.setTimeout(() => {
      mapApi.search(value).then((r) => {
        if (cancelled) return;
        setResults(r.places);
      }, () => undefined);
    }, 180);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [value, typed]);

  const usedMatches = useMemo(() => (typed ? matchUsed(value, used) : []), [typed, value, used]);
  // A town already listed as a used place isn't listed twice.
  const places = useMemo(() => {
    const seen = new Set(usedMatches.map((u) => u.name.toLowerCase()));
    return results.filter((r) => !seen.has(placeName(r).toLowerCase()));
  }, [results, usedMatches]);

  const nUsed = usedMatches.length;
  const options = nUsed + places.length + (extra ? 1 : 0);
  const showList = open && typed && (nUsed > 0 || places.length > 0 || (!!extra && value.trim().length >= 2));
  const at = Math.min(active, Math.max(options - 1, 0));

  function choose(i: number) {
    picking.current = true;
    setOpen(false);
    setTyped(false);
    if (i < nUsed) onPickUsed?.(usedMatches[i].name, usedMatches[i].point);
    else if (i < nUsed + places.length) onPick(places[i - nUsed]);
    else extra?.onChoose();
    window.setTimeout(() => (picking.current = false), 0);
  }

  function onKeyDown(e: React.KeyboardEvent<HTMLInputElement>) {
    if (e.key === "ArrowDown" && options) {
      e.preventDefault();
      setOpen(true);
      setActive((at + 1) % options);
    } else if (e.key === "ArrowUp" && options) {
      e.preventDefault();
      setActive((at - 1 + options) % options);
    } else if (e.key === "Enter") {
      e.preventDefault();
      if (showList) choose(at);
      else e.currentTarget.blur();
    } else if (e.key === "Escape" && showList) {
      e.stopPropagation();
      e.nativeEvent.stopImmediatePropagation();
      setOpen(false);
    }
  }

  const option = (i: number, content: React.ReactNode, className = "") => (
    <li
      key={i}
      id={`${listId}-${i}`}
      role="option"
      aria-selected={i === at}
      className={`${className}${i === at ? " active" : ""}`.trim() || undefined}
      onMouseDown={(e) => e.preventDefault()}
      onMouseEnter={() => setActive(i)}
      onClick={() => choose(i)}
    >
      {content}
    </li>
  );

  return (
    <div className="combo place-search">
      <div className="search-box">
        <input
          type="text"
          role="combobox"
          value={value}
          placeholder={placeholder}
          aria-label={label}
          aria-autocomplete="list"
          aria-expanded={showList}
          aria-controls={listId}
          aria-activedescendant={showList ? `${listId}-${at}` : undefined}
          autoComplete="off"
          autoFocus={autoFocus}
          onFocus={loadUsed}
          onChange={(e) => {
            onChange(e.target.value);
            setTyped(true);
            setOpen(true);
            setActive(0);
          }}
          onKeyDown={onKeyDown}
          onBlur={() => {
            setOpen(false);
            if (!picking.current) onCommit?.();
          }}
        />
      </div>
      {showList && (
        <ul className="suggestions" id={listId} role="listbox" aria-label={`${label}: matching places`}>
          {usedMatches.map((u, i) =>
            option(i, (
              <>
                <span>
                  {u.name}
                  <small>On {u.count.toLocaleString()} {u.count === 1 ? "photo" : "photos"}</small>
                </span>
                <History size={16} aria-label="Used before" />
              </>
            ), "used"),
          )}
          {places.map((r, j) =>
            option(nUsed + j, (
              <>
                <span>
                  {r.name}
                  <small>{[r.kind === "town" ? r.region : "", r.country].filter((x) => x && x !== r.name).join(", ") || KIND[r.kind]}</small>
                </span>
                {r.kind !== "town" && <small>{KIND[r.kind]}</small>}
              </>
            ), nUsed > 0 && j === 0 ? "after-used" : ""),
          )}
          {extra && option(nUsed + places.length, <><MapPin size={16} aria-hidden="true" /> {extra.label}</>, "extra")}
        </ul>
      )}
    </div>
  );
}
