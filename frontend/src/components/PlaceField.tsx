import { useEffect, useRef, useState } from "react";
import * as L from "leaflet";
import { MapPin, X } from "lucide-react";
import { mapApi, type MapPoint, type PhotoUpdate, type PlacePrecision, type PlaceResult } from "../api";
import { createBaseMap, MAP_CREDIT, type Palette } from "../map/baseMap";
import PlaceSearch, { placeName } from "./PlaceSearch";

const ZOOM: Record<PlacePrecision, number> = { exact: 12, town: 10, region: 6 };
const RADIUS: Record<PlacePrecision, number> = { exact: 0, town: 4000, region: 90000 };
const LAST_VIEW = "lastMapView";

/** A small map showing where a photo was taken; while picking, a click marks the spot. */
export function MiniMap({ place, picking, onPick, palette = "dark", height = 170 }: {
  place: MapPoint | null;
  picking: boolean;
  onPick: (lat: number, lon: number) => void;
  palette?: Palette;
  height?: number;
}) {
  const el = useRef<HTMLDivElement>(null);
  const map = useRef<L.Map | null>(null);
  const mark = useRef<L.Layer | null>(null);
  const pickRef = useRef(onPick);
  pickRef.current = onPick;
  const pickingRef = useRef(picking);
  pickingRef.current = picking;

  useEffect(() => {
    if (!el.current) return;
    const m = createBaseMap(el.current, palette, { zoomControl: true, scrollWheelZoom: "center" });
    const saved = JSON.parse(localStorage.getItem(LAST_VIEW) ?? "null") as [number, number, number] | null;
    m.setView(saved ? [saved[0], saved[1]] : [39, -95], saved ? Math.min(saved[2], 8) : 3);
    m.on("click", (e: L.LeafletMouseEvent) => pickingRef.current && pickRef.current(e.latlng.lat, e.latlng.lng));
    map.current = m;
    return () => {
      m.remove();
      map.current = null;
    };
  }, [palette]);

  useEffect(() => {
    const m = map.current;
    if (!m) return;
    m.invalidateSize();
    mark.current?.remove();
    mark.current = null;
    if (!place) return;
    const at: L.LatLngExpression = [place.lat, place.lon];
    mark.current = (place.precision === "exact"
      ? L.circleMarker(at, { radius: 8, color: "#fff", weight: 3, fillColor: "#4d7cf0", fillOpacity: 1 })
      : L.circle(at, { radius: RADIUS[place.precision], color: "#4d7cf0", weight: 2, fillColor: "#4d7cf0", fillOpacity: 0.2, className: "map-place-area" })
    ).addTo(m);
    m.setView(at, ZOOM[place.precision], { animate: false });
    localStorage.setItem(LAST_VIEW, JSON.stringify([place.lat, place.lon, ZOOM[place.precision]]));
  }, [place, height]);

  useEffect(() => {
    if (el.current) el.current.style.cursor = picking ? "crosshair" : "";
  }, [picking]);

  return (
    <div className="mini-map" style={{ height }}>
      <div ref={el} style={{ height: "100%" }} aria-label={picking ? "Map: click where the photo was taken" : "Map of where the photo was taken"} role="region" />
      <span className="mini-map-note">{picking ? "Click where it was taken" : place ? `${place.precision === "exact" ? "Exact spot" : place.precision === "town" ? "Town" : "Region"} · ${MAP_CREDIT}` : MAP_CREDIT}</span>
    </div>
  );
}

interface Props {
  location: string;
  place: MapPoint | null;
  onSave: (changes: PhotoUpdate) => void;
}

/** "Where": search for a place (or pick the spot on the map) and say how exact it is. */
export default function PlaceField({ location, place, onSave }: Props) {
  const [text, setText] = useState(location);
  const [picking, setPicking] = useState(false);
  const [suggestion, setSuggestion] = useState<PlaceResult | null>(null);

  useEffect(() => setText(location), [location]);

  // A place written by hand but not on the map yet: offer the best match.
  useEffect(() => {
    setSuggestion(null);
    if (place || location.trim().length < 2) return;
    let cancelled = false;
    mapApi.search(location).then((r) => !cancelled && setSuggestion(r.places[0] ?? null), () => undefined);
    return () => {
      cancelled = true;
    };
  }, [location, place]);

  function pick(p: PlaceResult) {
    const name = placeName(p);
    setText(name);
    setPicking(false);
    onSave({ location: name, place: { lat: p.lat, lon: p.lon, precision: p.precision } });
  }

  return (
    <div className="place-field">
      <PlaceSearch
        value={text}
        onChange={setText}
        onPick={pick}
        onPickUsed={(name, point) => {
          setText(name);
          setPicking(false);
          onSave({ location: name, ...(point ? { place: point } : {}) });
        }}
        onCommit={() => text.trim() !== location && onSave({ location: text.trim() })}
        label="Where was it taken?"
        placeholder="Search for a town, state or country"
        extra={{ label: "Pick the spot on the map instead", onChoose: () => setPicking(true) }}
      />
      {suggestion && !picking && (
        <div className="suggest-line">
          Not on the map yet.
          <button className="btn small" onClick={() => onSave({ place: { lat: suggestion.lat, lon: suggestion.lon, precision: suggestion.precision } })}>
            <MapPin size={15} aria-hidden="true" /> Put it at {suggestion.label}
          </button>
        </div>
      )}
      {(place || picking) && (
        <MiniMap
          place={place}
          picking={picking}
          height={picking ? 240 : 170}
          onPick={(lat, lon) => {
            setPicking(false);
            onSave({ place: { lat, lon, precision: "exact" } });
          }}
        />
      )}
      {picking ? (
        <div className="button-pair">
          <button className="btn small" onClick={() => setPicking(false)}>Cancel</button>
        </div>
      ) : place ? (
        <>
          <div className="segmented" role="radiogroup" aria-label="How exact is the place?">
            {(["exact", "town", "region"] as const).map((p) => (
              <button key={p} role="radio" aria-checked={place.precision === p} className={`btn${place.precision === p ? " active" : ""}`}
                      onClick={() => place.precision !== p && onSave({ place: { ...place, precision: p } })}>
                {p === "exact" ? "Exact spot" : p === "town" ? "Town" : "Region"}
              </button>
            ))}
          </div>
          <div className="suggest-line">
            <button className="btn small" onClick={() => setPicking(true)}><MapPin size={15} aria-hidden="true" /> Move the spot</button>
            <button className="btn small" onClick={() => onSave({ place: {} })}><X size={15} aria-hidden="true" /> Take off the map</button>
          </div>
        </>
      ) : !suggestion && (
        <div className="suggest-line">
          <button className="btn small" onClick={() => setPicking(true)}><MapPin size={15} aria-hidden="true" /> Pick the spot on the map</button>
        </div>
      )}
    </div>
  );
}
