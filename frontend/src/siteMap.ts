/**
 * The family website's map: the app's own offline map (baseMap.ts), with its
 * shapes and town names read from files uploaded with the website instead of
 * from the app. Built into backend/app/share/site/map.js by
 * scripts/build-site-map.mjs; the website loads it only when someone opens a map.
 */
import "leaflet/dist/leaflet.css";
import * as L from "leaflet";
import { MarkerClusterGroup, type MarkerCluster } from "leaflet.markercluster";
import type { FeatureCollection } from "geojson";
import { createBaseMap, setMapSource, MAP_CREDIT } from "./map/baseMap";

export interface SitePhoto {
  id: string;
  thumb: string;
  title: string | null;
  lat: number | null;
  lon: number | null;
  year: number | null;
}

type Town = [name: string, lat: number, lon: number, population: number];

async function unzipJson<T>(url: string): Promise<T> {
  const res = await fetch(url, { credentials: "same-origin" });
  if (!res.ok || !res.body) throw new Error("The map couldn't be loaded.");
  if (typeof DecompressionStream === "undefined") throw new Error("This browser is too old to show the map.");
  return new Response(res.body.pipeThrough(new DecompressionStream("gzip"))).json() as Promise<T>;
}

let towns: Promise<Town[]> | null = null;

/** The same rule as the app (places.labels): the biggest towns in view, more as you zoom in. */
async function labels(west: number, south: number, east: number, north: number, zoom: number) {
  towns ??= unzipJson<Town[]>("/assets/map/labels.json.gz").catch((e) => {
    towns = null;
    throw e;
  });
  const all = await towns;
  const minPop = zoom <= 3 ? 2_000_000 : zoom <= 5 ? 500_000 : zoom <= 6 ? 100_000 : zoom <= 8 ? 25_000 : zoom <= 10 ? 5_000 : 0;
  const inLon = west <= east ? (lon: number) => lon >= west && lon <= east : (lon: number) => lon >= west || lon <= east;
  const out = [];
  for (const [name, lat, lon, population] of all) { // already biggest first
    if (population < minPop) break;
    if (lat < south || lat > north || !inLon(lon)) continue;
    out.push({ name, lat, lon, population });
    if (out.length >= 80) break;
  }
  return { labels: out };
}

setMapSource({
  layer: (name: string) => unzipJson<FeatureCollection>(`/assets/map/${name}.json.gz`),
  labels,
});

const esc = (s: string) => s.replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);

function tileHtml(photo: SitePhoto, count: number) {
  return `<span class="map-cluster"><img src="${esc(photo.thumb)}" alt="" draggable="false">${
    count > 1 ? `<b>${count > 999 ? `${Math.round(count / 100) / 10}k` : count}</b>` : ""
  }</span>`;
}

export interface FamilyMap {
  /** Put these photos on the map; the first time, fit the view to them. */
  setPhotos(photos: SitePhoto[]): void;
  zoomTo(bounds: L.LatLngBounds): void;
  destroy(): void;
}

export const credit = MAP_CREDIT;

export function createFamilyMap(
  el: HTMLElement,
  opts: {
    dark: boolean;
    onPhoto: (photo: SitePhoto) => void;
    onCluster: (photos: SitePhoto[], bounds: L.LatLngBounds) => void;
    onBackground: () => void;
  },
): FamilyMap {
  const map = createBaseMap(el, opts.dark ? "dark" : "light");
  map.setView([39, -95], 4);
  map.on("click", opts.onBackground);
  const group = new MarkerClusterGroup({
    maxClusterRadius: 72,
    showCoverageOnHover: false,
    zoomToBoundsOnClick: false,
    spiderfyOnMaxZoom: false,
    iconCreateFunction: (cluster) => {
      const markers = cluster.getAllChildMarkers();
      const count = cluster.getChildCount();
      const first = (markers[0].options as { photo: SitePhoto }).photo;
      const size = count < 10 ? 60 : count < 100 ? 68 : 76;
      return L.divIcon({ html: tileHtml(first, count), className: "", iconSize: [size, size] });
    },
  });
  group.on("clusterclick", (e) => {
    const cluster = (e as unknown as { layer: MarkerCluster }).layer;
    const list = cluster.getAllChildMarkers().map((mk) => (mk.options as { photo: SitePhoto }).photo);
    list.sort((a, b) => (a.year ?? 9999) - (b.year ?? 9999));
    opts.onCluster(list, cluster.getBounds());
  });
  group.addTo(map);
  let fitted = false;

  return {
    setPhotos(photos) {
      group.clearLayers();
      const placed = photos.filter((p) => p.lat !== null && p.lon !== null);
      group.addLayers(placed.map((p) => {
        const mk = L.marker([p.lat!, p.lon!], {
          icon: L.divIcon({ html: tileHtml(p, 1), className: "", iconSize: [52, 52] }),
          title: p.title ?? "",
          keyboard: true,
          photo: p,
        } as L.MarkerOptions);
        mk.on("click", () => opts.onPhoto(p));
        return mk;
      }));
      if (!fitted && placed.length) {
        fitted = true;
        map.fitBounds(L.latLngBounds(placed.map((p) => [p.lat!, p.lon!] as [number, number])), { padding: [60, 60], maxZoom: 10 });
      }
    },
    zoomTo(bounds) {
      map.flyToBounds(bounds, { padding: [60, 60], maxZoom: 14, duration: 0.8 });
    },
    destroy() {
      map.remove();
    },
  };
}

export interface PlacePicker {
  destroy(): void;
}

/** Click or tap to drop a pin where a photo was taken (for editors). */
export function createPlacePicker(
  el: HTMLElement,
  opts: { dark: boolean; start: { lat: number; lon: number } | null; onPick: (lat: number, lon: number, zoom: number) => void },
): PlacePicker {
  const map = createBaseMap(el, opts.dark ? "dark" : "light");
  const pin = L.divIcon({ html: '<span class="map-pin"></span>', className: "", iconSize: [28, 28], iconAnchor: [14, 28] });
  let marker: L.Marker | null = null;
  const put = (lat: number, lon: number) => {
    if (marker) marker.setLatLng([lat, lon]);
    else marker = L.marker([lat, lon], { icon: pin, keyboard: false, interactive: false }).addTo(map);
  };
  if (opts.start) {
    put(opts.start.lat, opts.start.lon);
    map.setView([opts.start.lat, opts.start.lon], 9);
  } else {
    map.setView([39, -95], 4);
  }
  map.on("click", (e: L.LeafletMouseEvent) => {
    const { lat } = e.latlng;
    const lon = e.latlng.wrap().lng;
    put(lat, lon);
    opts.onPick(lat, lon, map.getZoom());
  });
  return { destroy: () => map.remove() };
}
