import { useEffect, useId, useRef, useState } from "react";
import { MapPin } from "lucide-react";
import { mapApi, type PlaceResult } from "../api";

interface Props {
  value: string;
  onChange: (text: string) => void;
  onPick: (place: PlaceResult) => void;
  onCommit?: () => void; // left the box without picking from the list
  label: string;
  placeholder?: string;
  extra?: { label: string; onChoose: () => void }; // e.g. "Pick the spot on the map instead"
  autoFocus?: boolean;
}

const KIND: Record<PlaceResult["kind"], string> = { town: "Town", region: "State or region", country: "Country" };

/** How a picked place is written on the photo: "Cleveland, Ohio" or "Ohio, United States". */
export function placeName(p: PlaceResult): string {
  if (p.kind === "country") return p.name;
  const within = p.kind === "town" ? p.region || p.country : p.country;
  return within && within !== p.name ? `${p.name}, ${within}` : p.name;
}

/** A search box for places, using the place list bundled with the app. */
export default function PlaceSearch({ value, onChange, onPick, onCommit, label, placeholder, extra, autoFocus }: Props) {
  const listId = useId();
  const [results, setResults] = useState<PlaceResult[]>([]);
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const [typed, setTyped] = useState(false); // only search after the person types, not for a saved value
  const picking = useRef(false);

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
        setActive(0);
      }, () => undefined);
    }, 180);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [value, typed]);

  const options = results.length + (extra ? 1 : 0);
  const showList = open && typed && (results.length > 0 || (!!extra && value.trim().length >= 2));

  function choose(i: number) {
    picking.current = true;
    setOpen(false);
    setTyped(false);
    if (i < results.length) onPick(results[i]);
    else extra?.onChoose();
    window.setTimeout(() => (picking.current = false), 0);
  }

  function onKeyDown(e: React.KeyboardEvent<HTMLInputElement>) {
    if (e.key === "ArrowDown" && options) {
      e.preventDefault();
      setOpen(true);
      setActive((a) => (a + 1) % options);
    } else if (e.key === "ArrowUp" && options) {
      e.preventDefault();
      setActive((a) => (a - 1 + options) % options);
    } else if (e.key === "Enter") {
      e.preventDefault();
      if (showList) choose(active);
      else e.currentTarget.blur();
    } else if (e.key === "Escape" && showList) {
      e.stopPropagation();
      e.nativeEvent.stopImmediatePropagation();
      setOpen(false);
    }
  }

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
          aria-activedescendant={showList ? `${listId}-${active}` : undefined}
          autoComplete="off"
          autoFocus={autoFocus}
          onChange={(e) => {
            onChange(e.target.value);
            setTyped(true);
            setOpen(true);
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
          {results.map((r, i) => (
            <li
              key={r.id}
              id={`${listId}-${i}`}
              role="option"
              aria-selected={i === active}
              className={i === active ? "active" : undefined}
              onMouseDown={(e) => e.preventDefault()}
              onMouseEnter={() => setActive(i)}
              onClick={() => choose(i)}
            >
              <span>
                {r.name}
                <small>{[r.kind === "town" ? r.region : "", r.country].filter((x) => x && x !== r.name).join(", ") || KIND[r.kind]}</small>
              </span>
              {r.kind !== "town" && <small>{KIND[r.kind]}</small>}
            </li>
          ))}
          {extra && (
            <li
              id={`${listId}-${results.length}`}
              role="option"
              aria-selected={active === results.length}
              className={`extra${active === results.length ? " active" : ""}`}
              onMouseDown={(e) => e.preventDefault()}
              onMouseEnter={() => setActive(results.length)}
              onClick={() => choose(results.length)}
            >
              <MapPin size={16} aria-hidden="true" /> {extra.label}
            </li>
          )}
        </ul>
      )}
    </div>
  );
}

