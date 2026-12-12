import { useEffect, useMemo, useRef, useState } from "react";
import * as L from "leaflet";
import { MarkerClusterGroup, type MarkerCluster } from "leaflet.markercluster";
import { MapPin, X, ZoomIn } from "lucide-react";
import { mapApi, NO_FILTERS, thumbUrl, type Facets, type Filters, type MapPhoto, type PhotoSummary } from "../api";
import { createBaseMap, MAP_CREDIT, type Palette } from "../map/baseMap";
import PlaceSearch from "./PlaceSearch";

interface Props {
  facets: Facets | null;
  reloadKey: number;
  onOpen: (photos: PhotoSummary[], index: number) => void;
  onAddPlaces: () => void;
}

interface Card {
  photos: MapPhoto[];
  bounds: L.LatLngBounds | null;
}

const LAST_VIEW = "mapPageView";
const ZOOM_FOR = { exact: 13, town: 10, region: 6 } as const;

const palette = (): Palette => (document.documentElement.dataset.theme === "dark" ? "dark" : "light");

/** The viewer works with photo summaries; the map knows enough to fill one in. */
const summary = (p: MapPhoto): PhotoSummary => ({
  id: p.id, v: p.v, title: p.title, date: p.date, year: p.year, added: "", place: p.place, w: null, h: null, filename: p.title,
});

function tileHtml(photo: MapPhoto, count: number) {
  return `<span class="map-cluster"><img src="${thumbUrl(photo)}" alt="" draggable="false">${
    count > 1 ? `<b>${count > 999 ? `${Math.round(count / 100) / 10}k` : count}</b>` : ""
  }</span>`;
}

/** "Lakewood, Ohio", or "3 places" when the photos were taken in several. */
function cardTitle(photos: MapPhoto[]) {
  const counts = new Map<string, number>();
  for (const p of photos) if (p.place) counts.set(p.place, (counts.get(p.place) ?? 0) + 1);
  if (counts.size === 0) return "Photos here";
  if (counts.size === 1) return [...counts.keys()][0];
  const top = [...counts.entries()].sort((a, b) => b[1] - a[1])[0][0];
  return `${top} and nearby`;
}

function yearsOf(photos: MapPhoto[]) {
  const years = photos.map((p) => p.year).filter((y): y is number => y !== null);
  if (!years.length) return "";
  const lo = Math.min(...years), hi = Math.max(...years);
  return lo === hi ? String(lo) : `${lo}–${hi}`;
}

export default function MapView({ facets, reloadKey, onOpen, onAddPlaces }: Props) {
  const el = useRef<HTMLDivElement>(null);
  const map = useRef<L.Map | null>(null);
  const group = useRef<MarkerClusterGroup | null>(null);
  const [photos, setPhotos] = useState<MapPhoto[] | null>(null);
  const [unplaced, setUnplaced] = useState(0);
  const [filters, setFilters] = useState<Filters>(NO_FILTERS);
  const [card, setCard] = useState<Card | null>(null);
  const [search, setSearch] = useState("");
  const [error, setError] = useState<string | null>(null);
  const fitted = useRef(false);
  const openRef = useRef(onOpen);
  openRef.current = onOpen;
  const photosRef = useRef<MapPhoto[]>([]);

  useEffect(() => {
    mapApi.photos(filters).then(
      (r) => {
        setPhotos(r.photos);
        setUnplaced(r.unplaced);
      },
      (e: Error) => setError(e.message),
    );
  }, [filters, reloadKey]);

  // The map itself, made once.
  useEffect(() => {
    if (!el.current) return;
    const m = createBaseMap(el.current, palette());
    const saved = JSON.parse(localStorage.getItem(LAST_VIEW) ?? "null") as [number, number, number] | null;
    if (saved) {
      m.setView([saved[0], saved[1]], saved[2]);
      fitted.current = true;
    } else {
      m.setView([39, -95], 4);
    }
    m.on("moveend", () => {
      const c = m.getCenter();
      localStorage.setItem(LAST_VIEW, JSON.stringify([c.lat, c.lng, m.getZoom()]));
    });
    m.on("click", () => setCard(null));

    const g = new MarkerClusterGroup({
      maxClusterRadius: 72,
      showCoverageOnHover: false,
      zoomToBoundsOnClick: false,
      spiderfyOnMaxZoom: false,
      iconCreateFunction: (cluster) => {
        const markers = cluster.getAllChildMarkers();
        const count = cluster.getChildCount();
        const first = (markers[0].options as { photo: MapPhoto }).photo;
        const size = count < 10 ? 60 : count < 100 ? 68 : 76;
        return L.divIcon({ html: tileHtml(first, count), className: "", iconSize: [size, size] });
      },
    });
    g.on("clusterclick", (e) => {
      const cluster = (e as unknown as { layer: MarkerCluster }).layer;
      const list = cluster.getAllChildMarkers().map((mk) => (mk.options as { photo: MapPhoto }).photo);
      list.sort((a, b) => (a.year ?? 9999) - (b.year ?? 9999) || a.id - b.id);
      setCard({ photos: list, bounds: cluster.getBounds() });
    });
    g.addTo(m);
    map.current = m;
    group.current = g;
    return () => {
      m.remove();
      map.current = null;
      group.current = null;
    };
  }, []);

  // Put the photos on the map.
  useEffect(() => {
    const m = map.current, g = group.current;
    if (!m || !g || !photos) return;
    photosRef.current = photos;
    g.clearLayers();
    setCard(null);
    const markers = photos.map((p, i) => {
      const mk = L.marker([p.lat, p.lon], {
        icon: L.divIcon({ html: tileHtml(p, 1), className: "", iconSize: [52, 52] }),
        title: p.title,
        keyboard: true,
        photo: p,
      } as L.MarkerOptions);
      mk.on("click", () => openRef.current(photosRef.current.map(summary), i));
      return mk;
    });
    g.addLayers(markers);
    if (!fitted.current && photos.length) {
      fitted.current = true;
      m.fitBounds(L.latLngBounds(photos.map((p) => [p.lat, p.lon] as [number, number])), { padding: [60, 60], maxZoom: 10 });
    }
  }, [photos]);

  const filtering = filters.decade !== null || filters.person !== null;
  const shown = card?.photos ?? [];
  const placedTotal = photos?.length ?? 0;
  const cardYears = useMemo(() => yearsOf(shown), [shown]);

  function goTo(p: { lat: number; lon: number; precision: keyof typeof ZOOM_FOR; bbox?: [number, number, number, number] }) {
    const m = map.current;
    if (!m) return;
    if (p.bbox && p.precision === "region") {
      const [w, s, e, n] = p.bbox;
      m.flyToBounds([[s, w], [n, e]], { padding: [40, 40], maxZoom: 9, duration: 0.8 });
    } else {
      m.flyTo([p.lat, p.lon], ZOOM_FOR[p.precision], { duration: 0.8 });
    }
  }

  return (
    <div className="map-page">
      <div ref={el} className="map-canvas" role="region" aria-label="Map of where your photos were taken" />

      <div className="map-float top-left">
        <div className="map-search">
          <PlaceSearch
            label="Go to a place"
            value={search}
            placeholder="Go to a place"
            onChange={setSearch}
            onPick={(p) => { setSearch(""); goTo(p); }}
          />
        </div>
        {facets && facets.decades.length > 0 && (
          <select className="map-select" aria-label="Decade" value={filters.decade ?? ""}
                  onChange={(e) => setFilters((f) => ({ ...f, decade: e.target.value ? Number(e.target.value) : null }))}>
            <option value="">Any decade</option>
            {facets.decades.map((d) => <option key={d.decade} value={d.decade}>{d.decade}s</option>)}
          </select>
        )}
        {facets && facets.people.length > 0 && (
          <select className="map-select" aria-label="Person" value={filters.person ?? ""}
                  onChange={(e) => setFilters((f) => ({ ...f, person: e.target.value ? Number(e.target.value) : null }))}>
            <option value="">Everyone</option>
            {facets.people.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select>
        )}
      </div>

      {card && shown.length > 0 && (
        <section className="map-card" aria-label={cardTitle(shown)}>
          <div className="map-card-head">
            <div>
              <h2>{cardTitle(shown)}</h2>
              <span>
                {shown.length.toLocaleString()} {shown.length === 1 ? "photo" : "photos"}
                {cardYears && `, ${cardYears}`}
              </span>
            </div>
            <button className="btn icon ghost small" aria-label="Close" onClick={() => setCard(null)}>
              <X size={18} aria-hidden="true" />
            </button>
          </div>
          <div className="map-card-grid">
            {shown.slice(0, 9).map((p, i) => (
              <button key={p.id} aria-label={`Open ${p.title}`} onClick={() => onOpen(shown.map(summary), i)}>
                <img src={thumbUrl(p)} alt="" loading="lazy" />
              </button>
            ))}
          </div>
          <div className="actions">
            <button className="btn primary" onClick={() => onOpen(shown.map(summary), 0)}>
              Show all {shown.length.toLocaleString()}
            </button>
            {card.bounds && (
              <button className="btn" onClick={() => {
                map.current?.flyToBounds(card.bounds!, { padding: [60, 60], maxZoom: 14, duration: 0.8 });
                setCard(null);
              }}>
                <ZoomIn size={18} aria-hidden="true" /> Zoom in
              </button>
            )}
          </div>
        </section>
      )}

      {photos && placedTotal === 0 && !filtering && (
        <div className="map-empty">
          <div className="empty-icon"><MapPin size={30} aria-hidden="true" /></div>
          <h2>No photos on the map yet</h2>
          <p>
            Open a photo and fill in “Where was it taken?”, or select several photos and choose Set place.
            They'll show up here, grouped by where they were taken.
          </p>
          {unplaced > 0 && <button className="btn primary" onClick={onAddPlaces}>Add places to photos</button>}
        </div>
      )}
      {photos && placedTotal === 0 && filtering && (
        <div className="map-empty">
          <h2>None of these photos are on the map</h2>
          <button className="btn" onClick={() => setFilters(NO_FILTERS)}>Show everyone, any decade</button>
        </div>
      )}

      {unplaced > 0 && placedTotal > 0 && (
        <div className="map-float bottom-left">
          <button className="map-chip" onClick={onAddPlaces}>
            {unplaced.toLocaleString()} {unplaced === 1 ? "photo has" : "photos have"} no place yet <b>Add places</b>
          </button>
        </div>
      )}
      {error && <div className="map-float bottom-left"><span className="map-chip">{error}</span></div>}
      <span className="map-credit">{MAP_CREDIT}</span>
    </div>
  );
}
