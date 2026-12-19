/**
 * The offline map: shapes bundled with the app (land, water, borders, roads),
 * cut into tiles in the browser with geojson-vt and drawn on canvas, plus town
 * names from the bundled place list. Nothing is fetched from the internet.
 *
 * Where the shapes and names come from is set once with setMapSource: the
 * app's own server in the app, uploaded files on the family website.
 */
import * as L from "leaflet";
import GeoJSONVT, { type LegacyFeature } from "geojson-vt";
import type { mapApi } from "../api";

export type MapSource = Pick<typeof mapApi, "layer" | "labels">;
let source: MapSource | null = null;

export function setMapSource(s: MapSource) {
  source = s;
  layers.clear();
}

function mapSource(): MapSource {
  if (!source) throw new Error("The map doesn't know where its shapes are.");
  return source;
}

export type Palette = "light" | "dark";

interface LayerStyle {
  name: string;
  fill?: (p: Colors) => string;
  stroke?: (p: Colors) => string;
  width?: (z: number, tags: Record<string, unknown>) => number;
  dash?: number[];
  show?: (z: number, tags: Record<string, unknown>) => boolean;
}

interface Colors {
  land: string;
  urban: string;
  water: string;
  river: string;
  state: string;
  border: string;
  road: string;
  roadMinor: string;
}

export const COLORS: Record<Palette, Colors> = {
  light: {
    land: "#f3f2ed", urban: "#e6e1d6", water: "#c9d6e0", river: "#a7bccc",
    state: "#b6b0c4", border: "#958fa8", road: "#e7c78f", roadMinor: "#ffffff",
  },
  dark: {
    land: "#2a2e33", urban: "#363a40", water: "#1d2a36", river: "#2c4052",
    state: "#4d5260", border: "#6b7183", road: "#6e6047", roadMinor: "#3d4249",
  },
};

const rank = (tags: Record<string, unknown>) => Number(tags.r ?? 10);

const STYLES: LayerStyle[] = [
  { name: "land", fill: (c) => c.land },
  { name: "urban", fill: (c) => c.urban, show: (z) => z >= 6 },
  { name: "lakes", fill: (c) => c.water, show: (z, t) => rank(t) <= z + 3 },
  { name: "rivers", stroke: (c) => c.river, width: (z) => (z >= 8 ? 1.6 : 1), show: (z, t) => rank(t) <= z + 2 },
  { name: "roads", stroke: (c) => c.roadMinor, width: (z) => (z >= 9 ? 2 : 1.2), show: (z, t) => !t.m && z >= 7 },
  { name: "roads", stroke: (c) => c.road, width: (z) => (z >= 9 ? 2.6 : z >= 7 ? 1.8 : 1.1), show: (z, t) => !!t.m && z >= 5 && rank(t) <= z + 2 },
  { name: "states", stroke: (c) => c.state, width: () => 1, dash: [4, 3], show: (z) => z >= 3 },
  { name: "borders", stroke: (c) => c.border, width: (z) => (z >= 5 ? 1.5 : 1) },
];

const NAMES = [...new Set(STYLES.map((s) => s.name))];
/** Drawn as soon as they arrive; the rest fill in when they do. */
const FIRST = ["land", "borders"];
const layers = new Map<string, Promise<GeoJSONVT>>();
const ready: Record<string, GeoJSONVT> = {};

function loadLayer(name: string): Promise<GeoJSONVT> {
  let p = layers.get(name);
  if (!p) {
    const src = mapSource();
    p = src.layer(name).then(
      (data) => (ready[name] = new GeoJSONVT(data, { maxZoom: 14, indexMaxZoom: 4, tolerance: 3, buffer: 32 })),
      (e: Error) => {
        layers.delete(name); // try again next time
        throw e;
      },
    );
    layers.set(name, p);
  }
  return p;
}

/** Load and index the map shapes once; every map in the app shares them. */
export function loadShapes(): Promise<Record<string, GeoJSONVT>> {
  return Promise.all(NAMES.map(loadLayer)).then(() => ({ ...ready }));
}

const EXTENT = 4096;

function drawFeature(ctx: CanvasRenderingContext2D, f: LegacyFeature, scale: number) {
  if (f.type === 1) return;
  ctx.beginPath();
  for (const ring of f.geometry) {
    ring.forEach(([x, y], i) => (i ? ctx.lineTo(x * scale, y * scale) : ctx.moveTo(x * scale, y * scale)));
    if (f.type === 3) ctx.closePath();
  }
}

class ShapeLayer extends L.GridLayer {
  palette: Palette;
  partial = false; // some tiles were drawn before every shape had arrived

  constructor(palette: Palette, options?: L.GridLayerOptions) {
    super(options);
    this.palette = palette;
  }

  createTile(coords: L.Coords, done: L.DoneCallback): HTMLElement {
    const size = this.getTileSize();
    const dpr = window.devicePixelRatio || 1;
    const canvas = document.createElement("canvas");
    canvas.width = size.x * dpr;
    canvas.height = size.y * dpr;
    const colors = COLORS[this.palette];
    Promise.all(FIRST.map(loadLayer)).then(
      () => {
        const idx = ready;
        if (NAMES.some((n) => !idx[n])) this.partial = true;
        const ctx = canvas.getContext("2d");
        if (!ctx) return done(undefined, canvas);
        const n = 2 ** coords.z;
        const x = ((coords.x % n) + n) % n;
        const scale = (size.x * dpr) / EXTENT;
        ctx.lineJoin = "round";
        ctx.lineCap = "round";
        for (const style of STYLES) {
          const tile = idx[style.name]?.getTile(coords.z, x, coords.y);
          if (!tile) continue;
          if (style.fill) ctx.fillStyle = style.fill(colors);
          if (style.stroke) ctx.strokeStyle = style.stroke(colors);
          ctx.setLineDash(style.dash ?? []);
          for (const f of tile.features) {
            const tags = f.tags ?? {};
            if (style.show && !style.show(coords.z, tags)) continue;
            drawFeature(ctx, f, scale);
            if (style.fill) ctx.fill("evenodd");
            if (style.stroke) {
              ctx.lineWidth = (style.width?.(coords.z, tags) ?? 1) * dpr;
              ctx.stroke();
            }
          }
        }
        done(undefined, canvas);
      },
      (e: Error) => done(e, canvas),
    );
    return canvas;
  }
}

const escapeHtml = (s: string) => s.replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);

/** Town names, the biggest first, more of them as you zoom in. */
function addLabels(map: L.Map) {
  const group = L.layerGroup().addTo(map);
  let seq = 0;
  let timer = 0;
  let gone = false;
  map.on("unload", () => {
    gone = true;
    window.clearTimeout(timer);
  });
  const refresh = () => {
    if (gone) return;
    window.clearTimeout(timer);
    timer = window.setTimeout(async () => {
      const mine = ++seq;
      const b = map.getBounds();
      const z = map.getZoom();
      try {
        const { labels } = await mapSource().labels(
          Math.max(-180, b.getWest()), Math.max(-85, b.getSouth()), Math.min(180, b.getEast()), Math.min(85, b.getNorth()), Math.round(z),
        );
        if (mine !== seq || gone) return;
        group.clearLayers();
        const placed: L.Point[] = [];
        for (const l of labels) {
          const pt = map.latLngToContainerPoint([l.lat, l.lon]);
          if (placed.some((p) => Math.abs(p.x - pt.x) < 90 && Math.abs(p.y - pt.y) < 22)) continue; // don't overlap
          placed.push(pt);
          L.marker([l.lat, l.lon], {
            interactive: false,
            keyboard: false,
            icon: L.divIcon({
              className: "",
              html: `<span class="map-label${l.population > 500000 ? " big" : ""}">${escapeHtml(l.name)}</span>`,
              iconSize: [0, 0],
            }),
          }).addTo(group);
        }
      } catch {
        /* names are a nicety; the map works without them */
      }
    }, 150);
  };
  map.on("moveend zoomend", refresh);
  refresh();
  return group;
}

export function createBaseMap(el: HTMLElement, palette: Palette, options: L.MapOptions = {}): L.Map {
  const map = L.map(el, {
    attributionControl: false,
    zoomControl: true,
    minZoom: 2,
    maxZoom: 14,
    worldCopyJump: true,
    maxBounds: [[-85, -540], [85, 540]],
    ...options,
  });
  map.getContainer().style.background = COLORS[palette].water;
  const shapes = new ShapeLayer(palette, { tileSize: 256, keepBuffer: 2, updateWhenZooming: false }).addTo(map);
  loadShapes().then(() => {
    if (shapes.partial && map.hasLayer(shapes)) {
      shapes.partial = false;
      shapes.redraw();
    }
  }, () => undefined);
  addLabels(map);
  return map;
}

export const MAP_CREDIT = "Map data: Natural Earth, GeoNames";
