// The family website: the list of albums, an album's photos, and looking at
// one photo with its story. Plain JavaScript, no libraries; it reads the
// album's details from the page itself and talks only to this website.
"use strict";

const ICONS = {
  images: '<path d="m22 11-1.296-1.296a2.4 2.4 0 0 0-3.408 0L11 16"/><path d="M4 8a2 2 0 0 0-2 2v10a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2"/><circle cx="13" cy="7" r="1" fill="currentColor"/><rect x="8" y="2" width="14" height="14" rx="2"/>',
  back: '<path d="m12 19-7-7 7-7"/><path d="M19 12H5"/>',
  prev: '<path d="m15 18-6-6 6-6"/>',
  next: '<path d="m9 18 6-6-6-6"/>',
  date: '<path d="M8 2v3"/><path d="M16 2v3"/><rect x="3" y="3" width="18" height="18" rx="2"/><path d="M3 9h18"/><path d="M8 13h.01"/><path d="M12 13h.01"/><path d="M16 13h.01"/><path d="M8 17h.01"/><path d="M12 17h.01"/><path d="M16 17h.01"/>',
  place: '<path d="M20 10c0 4.993-5.539 10.193-7.399 11.799a1 1 0 0 1-1.202 0C9.539 20.193 4 14.993 4 10a8 8 0 0 1 16 0"/><circle cx="12" cy="10" r="3"/>',
  people: '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><path d="M16 3.128a4 4 0 0 1 0 7.744"/><path d="M22 21v-2a4 4 0 0 0-3-3.87"/><circle cx="9" cy="7" r="4"/>',
  ai: '<path d="M11.017 2.814a1 1 0 0 1 1.966 0l1.051 5.558a2 2 0 0 0 1.594 1.594l5.558 1.051a1 1 0 0 1 0 1.966l-5.558 1.051a2 2 0 0 0-1.594 1.594l-1.051 5.558a1 1 0 0 1-1.966 0l-1.051-5.558a2 2 0 0 0-1.594-1.594l-5.558-1.051a1 1 0 0 1 0-1.966l5.558-1.051a2 2 0 0 0 1.594-1.594z"/><path d="M20 2v4"/><path d="M22 4h-4"/><circle cx="4" cy="20" r="2"/>',
  download: '<path d="M12 15V3"/><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="m7 10 5 5 5-5"/>',
  compare: '<path d="M12 2v20"/><path d="M16 3h3a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-3"/><path d="M8 3H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h3"/>',
  details: '<rect width="18" height="18" x="3" y="3" rx="2"/><path d="M15 3v18"/>',
  album: '<path d="M11 3v7.751a.25.25 0 0 0 .407.195l2.28-1.834a.5.5 0 0 1 .627 0l2.28 1.834a.25.25 0 0 0 .406-.195V3"/><rect x="3" y="3" width="18" height="18" rx="2"/>',
  signout: '<path d="m16 17 5-5-5-5"/><path d="M21 12H9"/><path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/>',
  send: '<path d="M10.03 15.76a3 3 0 0 0-1.8-1.8l-5.71-2.08a1 1 0 0 1 .1-1.8l17-7a1 1 0 0 1 1.3 1.3l-7 17a1 1 0 0 1-1.86-.04z"/><path d="M20.7 3.3 9.34 14.66"/>',
  search: '<path d="m21 21-4.34-4.34"/><circle cx="11" cy="11" r="8"/>',
  x: '<path d="M18 6 6 18"/><path d="m6 6 12 12"/>',
  map: '<path d="M14.106 5.553a2 2 0 0 0 1.788 0l3.659-1.83A1 1 0 0 1 21 4.619v12.764a1 1 0 0 1-.553.894l-4.553 2.277a2 2 0 0 1-1.788 0l-4.212-2.106a2 2 0 0 0-1.788 0l-3.659 1.83A1 1 0 0 1 3 19.381V6.618a1 1 0 0 1 .553-.894l4.553-2.277a2 2 0 0 1 1.788 0z"/><path d="M15 5.764v15"/><path d="M9 3.236v15"/>',
  grid: '<rect width="7" height="7" x="3" y="3" rx="1"/><rect width="7" height="7" x="14" y="3" rx="1"/><rect width="7" height="7" x="14" y="14" rx="1"/><rect width="7" height="7" x="3" y="14" rx="1"/>',
  zoomin: '<circle cx="11" cy="11" r="8"/><line x1="21" x2="16.65" y1="21" y2="16.65"/><line x1="11" x2="11" y1="8" y2="14"/><line x1="8" x2="14" y1="11" y2="11"/>',
  ask: '<path d="M2.992 16.342a2 2 0 0 1 .094 1.167l-1.065 3.29a1 1 0 0 0 1.236 1.168l3.413-.998a2 2 0 0 1 1.099.092 10 10 0 1 0-4.777-4.719"/><path d="M9 9.5a3 2.5 0 0 1 6 0c0 2-2 2-3 3.5"/><path d="M12 17h.01"/>',
};

function icon(name, cls = "") {
  const span = document.createElement("span");
  span.innerHTML = `<svg class="icon ${cls}" viewBox="0 0 24 24" aria-hidden="true">${ICONS[name]}</svg>`;
  return span.firstChild;
}

/** h("div", {className: "x", onclick}, child, "text", …): a small element builder. */
function h(tag, props, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "className") el.className = v;
    else if (k === "style") Object.assign(el.style, v);
    else if (k in el && typeof v !== "string") el[k] = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
}

/** Like replaceChildren, but leaves out nothing-values the way h() does. */
function fill(el, ...children) {
  el.replaceChildren(...children.flat().filter((c) => c !== null && c !== undefined && c !== false));
}

const plural = (n, one, many) => `${n.toLocaleString()} ${n === 1 ? one : many}`;
const photosText = (n) => plural(n, "photo", "photos");

async function getJson(url, options) {
  const res = await fetch(url, { credentials: "same-origin", ...options });
  if (!res.ok) {
    let message = "Something went wrong. Please try again in a moment.";
    try {
      const data = await res.json();
      if (data && typeof data.error === "string") message = data.error;
    } catch { /* keep the general message */ }
    throw new Error(message);
  }
  return res.json();
}

/** The brand and who is signed in, above the white work surface. */
function siteHead(title, email) {
  return h("header", { className: "site-head" },
    h("a", { className: "brand", href: "/" }, h("span", { className: "brand-mark" }, icon("images")), title),
    h("span", { className: "spacer" }),
    email && h("span", { className: "who", title: email }, email),
    h("a", { className: "btn small ghost", href: "/cdn-cgi/access/logout", title: "Sign out", "aria-label": "Sign out" },
      icon("signout", "sm"), h("span", { className: "label" }, "Sign out")),
  );
}

// --- Finding photos: words, a person, a place, a decade (like searching in the app) ----

/** Lower case, no accents: "José" finds "Jose". */
const fold = (s) => String(s ?? "").normalize("NFKD").replace(/[̀-ͯ]/g, "").toLowerCase();

function searchText(p) {
  p._text ??= fold([p.title, p.date, p.place, p.story, ...(p.people || []), p.albumName].filter(Boolean).join("\n"));
  return p._text;
}

const decadeOf = (p) => (p.year === null || p.year === undefined ? null : Math.floor(p.year / 10) * 10);

function readFilters() {
  const q = new URLSearchParams(location.search);
  return {
    q: q.get("q") || "", person: q.get("person") || "", place: q.get("place") || "", decade: q.get("decade") || "",
    view: q.get("view") === "map" ? "map" : "grid",
  };
}

/** Keep the search in the address, so Back, reload and shared links keep it. */
function writeFilters(f) {
  const q = new URLSearchParams();
  for (const k of ["q", "person", "place", "decade"]) if (f[k]) q.set(k, f[k]);
  if (f.view === "map") q.set("view", "map");
  const search = q.toString();
  const next = location.pathname + (search ? `?${search}` : "") + location.hash;
  if (next !== location.pathname + location.search + location.hash) history.replaceState(history.state, "", next);
}

const filtering = (f) => !!(f.q.trim() || f.person || f.place || f.decade);

function matches(p, f, words) {
  if (f.person && !(p.people || []).includes(f.person)) return false;
  if (f.place && p.place !== f.place) return false;
  if (f.decade && String(decadeOf(p)) !== f.decade) return false;
  if (!words.length) return true;
  const text = searchText(p);
  return words.every((w) => text.includes(w));
}

/** The people, places and decades in these photos, the most photos first. */
function facetsOf(photos) {
  const count = (values) => {
    const m = new Map();
    for (const v of values) if (v !== null && v !== undefined && v !== "") m.set(v, (m.get(v) || 0) + 1);
    return [...m.entries()].sort((a, b) => b[1] - a[1] || String(a[0]).localeCompare(String(b[0])));
  };
  return {
    people: count(photos.flatMap((p) => p.people || [])),
    places: count(photos.map((p) => p.place)),
    decades: count(photos.map(decadeOf)).sort((a, b) => a[0] - b[0]),
  };
}

// --- Photos in rows, grouped by year (or by album, when searching every album) ----------

const GAP = 6;
const aspectOf = (p) => (p.w && p.h ? Math.min(3, Math.max(0.33, p.w / p.h)) : 1.33);

function groupsOf(photos, by) {
  const keyOf = by === "album" ? (p) => p.album : (p) => (p.year === null ? "unknown" : String(p.year));
  const labelOf = by === "album" ? (p) => p.albumName : (p) => (p.year === null ? "Date unknown" : String(p.year));
  const groups = [];
  photos.forEach((p, i) => {
    const key = keyOf(p);
    const last = groups[groups.length - 1];
    if (last && last.key === key) last.items.push(i);
    else groups.push({ key, label: labelOf(p), items: [i] });
  });
  return groups;
}

/** Rows that fill the width exactly, each photo at its own shape (the app's layout). */
function justify(photos, items, width, target) {
  const rows = [];
  let row = [];
  let sum = 0;
  const flush = (last) => {
    if (!row.length) return;
    let height = (width - GAP * (row.length - 1)) / sum;
    if (last && height > target) height = target;
    height = Math.min(height, target * 1.6);
    rows.push({ height: Math.round(height), tiles: row.map((i) => ({ i, width: Math.floor(aspectOf(photos[i]) * height) })) });
    row = [];
    sum = 0;
  };
  for (const i of items) {
    row.push(i);
    sum += aspectOf(photos[i]);
    if ((width - GAP * (row.length - 1)) / sum <= target) flush(false);
  }
  flush(true);
  return rows;
}

function photoGrid(photos, by, onOpen) {
  const grid = h("div", { className: "grid-inner" });
  const groups = groupsOf(photos, by);
  const showGroups = groups.length > 1 || (groups[0] && groups[0].key !== "unknown");
  let lastWidth = 0;
  const layout = () => {
    const width = grid.clientWidth - parseFloat(getComputedStyle(grid).paddingLeft) * 2;
    if (!width || Math.abs(width - lastWidth) < 1) return;
    lastWidth = width;
    const target = width < 500 ? 140 : width < 900 ? 180 : 220;
    grid.replaceChildren(...groups.flatMap((g) => [
      showGroups && h("div", { className: "group-head" },
        by === "album" ? h("h2", {}, h("a", { href: `/albums/${g.key}/` }, g.label)) : h("h2", {}, g.label),
        h("span", {}, photosText(g.items.length))),
      ...justify(photos, g.items, width, target).map((r) => h("div", { className: "grid-row", style: { height: `${r.height}px` } },
        r.tiles.map(({ i, width: w }) => {
          const p = photos[i];
          return h("div", { className: "tile", style: { width: `${w}px` } },
            h("button", { className: "tile-open", "aria-label": p.title || p.date || `Photo ${i + 1}`, onclick: () => onOpen(photos, i) },
              h("img", { src: p.thumb, alt: "", loading: "lazy", decoding: "async" })),
            (p.title || p.date) && h("div", { className: "tile-cap" }, p.title || p.date, p.title && p.date && h("small", {}, p.date)),
          );
        }))),
    ].filter(Boolean)));
  };
  const observer = new ResizeObserver(layout);
  observer.observe(grid);
  return { el: grid, stop: () => observer.disconnect() };
}

// --- The map (the app's map, loaded the first time someone opens it) ---------------------

const VERSION = document.currentScript ? new URL(document.currentScript.src).search : "";
let mapModule = null;

function loadMap() {
  if (!document.querySelector("link[data-map-css]")) {
    document.head.append(h("link", { rel: "stylesheet", href: `/assets/map.css${VERSION}`, "data-map-css": "" }));
  }
  mapModule ??= import(`/assets/map.js${VERSION}`).catch((e) => {
    mapModule = null;
    throw e;
  });
  return mapModule;
}

/** "Lakewood, Ohio", or "Lakewood, Ohio and nearby" when the photos were taken in several places. */
function cardTitle(photos) {
  const counts = new Map();
  for (const p of photos) if (p.place) counts.set(p.place, (counts.get(p.place) || 0) + 1);
  if (counts.size === 0) return "Photos here";
  const top = [...counts.entries()].sort((a, b) => b[1] - a[1])[0][0];
  return counts.size === 1 ? top : `${top} and nearby`;
}

function yearsOf(photos) {
  const years = photos.map((p) => p.year).filter((y) => y !== null && y !== undefined);
  if (!years.length) return "";
  const lo = Math.min(...years), hi = Math.max(...years);
  return lo === hi ? String(lo) : `${lo}–${hi}`;
}

function mapView(onOpen) {
  const canvas = h("div", { className: "map-canvas", role: "region", "aria-label": "Map of where the photos were taken" });
  const overlay = h("div", { className: "map-overlay" });
  const el = h("div", { className: "map-page" }, canvas, overlay, h("span", { className: "map-credit" }, "Map data: Natural Earth, GeoNames"));
  let fmap = null;
  let gone = false;
  let pending = [];
  let card = null;

  const closeCard = () => {
    if (card) card.remove();
    card = null;
  };
  const showCard = (list, bounds) => {
    closeCard();
    const years = yearsOf(list);
    card = h("section", { className: "map-card", "aria-label": cardTitle(list) },
      h("div", { className: "map-card-head" },
        h("div", {}, h("h2", {}, cardTitle(list)), h("span", {}, photosText(list.length) + (years ? `, ${years}` : ""))),
        h("button", { className: "btn icon ghost small", "aria-label": "Close", onclick: closeCard }, icon("x", "sm"))),
      h("div", { className: "map-card-grid" },
        list.slice(0, 9).map((p, i) => h("button", { "aria-label": `Open ${p.title || "photo"}`, onclick: () => onOpen(list, i) },
          h("img", { src: p.thumb, alt: "", loading: "lazy" })))),
      h("div", { className: "actions" },
        h("button", { className: "btn primary", onclick: () => onOpen(list, 0) }, `Show all ${list.length.toLocaleString()}`),
        h("button", { className: "btn", onclick: () => { fmap.zoomTo(bounds); closeCard(); } }, icon("zoomin", "sm"), "Zoom in")),
    );
    el.append(card);
  };

  const notes = (photos) => {
    const placed = photos.filter((p) => p.lat !== null && p.lat !== undefined).length;
    const unplaced = photos.length - placed;
    fill(overlay,
      placed === 0 ? h("div", { className: "map-empty" },
        h("div", { className: "empty-icon" }, icon("place")),
        h("h2", {}, photos.length ? "None of these photos are on the map" : "No photos to show"),
        h("p", {}, "Only photos with a place set in the family archive show up on the map.")) : null,
      placed > 0 && unplaced > 0 ? h("div", { className: "map-float bottom-left" },
        h("span", { className: "map-chip" }, `${plural(unplaced, "photo has", "photos have")} no place on the map`)) : null,
    );
  };

  loadMap().then((mod) => {
    if (gone) return;
    fmap = mod.createFamilyMap(canvas, {
      dark: matchMedia("(prefers-color-scheme: dark)").matches,
      onPhoto: (p) => {
        const placed = pending.filter((q) => q.lat !== null && q.lat !== undefined);
        onOpen(placed, placed.indexOf(p));
      },
      onCluster: showCard,
      onBackground: closeCard,
    });
    fmap.setPhotos(pending);
  }, () => {
    if (!gone) overlay.replaceChildren(h("div", { className: "map-empty" }, h("h2", {}, "The map couldn't be opened"),
      h("p", {}, "Please check your internet connection and reload the page.")));
  });

  return {
    el,
    setPhotos(photos) {
      pending = photos;
      closeCard();
      notes(photos);
      if (fmap) fmap.setPhotos(photos);
    },
    stop() {
      gone = true;
      if (fmap) fmap.destroy();
    },
  };
}

// --- Browsing: a search box, filters, and photos as a grid or on a map ------------------

/**
 * One page of photos to look through: an album, or every album at once.
 *   heading, back, note   the top of the page
 *   photos                the photos, or a promise of them
 *   by                    group the grid by "year" or "album"
 *   covers                what to show before anything is searched (the album covers), or null
 *   gridLabel             what the grid button is called: "Photos" or "Albums"
 *   backLabel             the viewer's way back: "Back to album" or "Back"
 */
function browse(root, head, cfg) {
  let photos = [];
  let loaded = false;
  let shown = [];
  const f = readFilters();
  let current = null; // the grid or the map on show
  let currentKind = "";
  let timer = 0;

  const input = h("input", {
    type: "search", value: f.q, placeholder: "Search names, places, stories…", "aria-label": "Search photos", enterKeyHint: "search",
    oninput: () => {
      f.q = input.value;
      clear.hidden = !f.q;
      window.clearTimeout(timer);
      timer = window.setTimeout(update, 150);
    },
    onkeydown: (e) => { if (e.key === "Escape" && input.value) { e.preventDefault(); clear.click(); } },
  });
  const clear = h("button", {
    className: "btn small icon", type: "button", "aria-label": "Clear search", title: "Clear search", hidden: !f.q,
    onclick: () => { input.value = ""; f.q = ""; clear.hidden = true; update(); input.focus(); },
  }, icon("x", "sm"));
  const viewSwitch = h("div", { className: "segmented view-switch", role: "group", "aria-label": "Show as" });
  const filterbar = h("div", { className: "filterbar" });
  const body = h("div", { className: "browse-body" });

  root.replaceChildren(head, h("main", { className: "main" },
    h("div", { className: "topbar" }, cfg.back, h("h1", {}, cfg.heading),
      h("div", { className: "search", role: "search" }, icon("search"), input, clear), viewSwitch),
    cfg.note, filterbar, body));

  function select(label, key, any, options) {
    if (!options.length && !f[key]) return null;
    return h("select", {
      "aria-label": label, className: f[key] ? "set" : "",
      onchange: (e) => { f[key] = e.target.value; update(); },
    }, h("option", { value: "" }, any), options.map(([value, n, text]) =>
      h("option", { value: String(value), selected: String(value) === f[key] }, `${text ?? value} (${n.toLocaleString()})`)));
  }

  function renderFilterbar() {
    const facets = facetsOf(photos);
    const active = filtering(f);
    const count = !loaded ? "Looking through the photos…"
      : active ? `${shown.length.toLocaleString()} of ${photosText(photos.length)}`
      : cfg.covers && f.view === "grid" ? cfg.coverCount : photosText(photos.length);
    fill(filterbar,
      h("span", { className: "count-text", role: "status" }, count),
      loaded && select("Person", "person", "Everyone", facets.people),
      loaded && select("Place", "place", "Anywhere", facets.places),
      loaded && select("Decade", "decade", "Any decade", facets.decades.map(([d, n]) => [d, n, `${d}s`])),
      active && h("button", {
        className: "btn small ghost", onclick: () => {
          Object.assign(f, { q: "", person: "", place: "", decade: "" });
          input.value = "";
          clear.hidden = true;
          update();
        },
      }, "Clear"),
    );
  }

  function renderSwitch() {
    const item = (view, label, ic) => h("button", {
      className: `btn small${f.view === view ? " active" : ""}`, "aria-pressed": String(f.view === view), "aria-label": label,
      onclick: () => { if (f.view !== view) { f.view = view; update(); } },
    }, icon(ic, "sm"), h("span", { className: "label" }, label));
    viewSwitch.replaceChildren(item("grid", cfg.gridLabel, cfg.covers ? "album" : "grid"), item("map", "Map", "map"));
  }

  function show(kind, make) {
    if (current && currentKind === kind && kind === "map") return current;
    if (current) current.stop();
    current = make();
    currentKind = kind;
    body.replaceChildren(current.el);
    return current;
  }

  function renderBody() {
    if (f.view === "map") {
      if (!loaded) return show("waiting", () => ({ el: h("div", { className: "center-fill muted" }, "Opening the map…"), stop() {} }));
      show("map", () => mapView(open)).setPhotos(shown);
      return;
    }
    if (cfg.covers && !filtering(f)) {
      show("covers", () => ({ el: cfg.covers(), stop() {} }));
      return;
    }
    if (!loaded) {
      show("waiting", () => ({ el: h("div", { className: "center-fill muted" }, "Looking through the photos…"), stop() {} }));
      return;
    }
    if (!shown.length) {
      show("none", () => ({
        el: h("div", { className: "center-fill" }, h("div", { className: "empty" },
          h("div", { className: "empty-icon" }, icon("search")),
          h("h2", {}, photos.length ? "No photos match" : "No photos here yet"),
          photos.length > 0 && h("p", { className: "lead" }, "Try fewer words, or a different person or place."))),
        stop() {},
      }));
      return;
    }
    show("grid", () => photoGrid(shown, cfg.by, open));
  }

  function update() {
    window.clearTimeout(timer);
    writeFilters(f);
    const words = fold(f.q).split(/\s+/).filter(Boolean);
    shown = photos.filter((p) => matches(p, f, words));
    renderFilterbar();
    renderSwitch();
    renderBody();
  }

  // Each photo has its own address (…#photo=…), so the browser's Back button closes it and links can be shared.
  let pushed = false; // opening a photo added a history entry: Back takes it away again
  const viewer = makeViewer({
    backLabel: cfg.backLabel,
    showAlbum: cfg.by === "album",
    onChange: (p) => {
      const hash = p ? `#photo=${p.id}` : "";
      if (location.hash !== hash) history.replaceState(null, "", hash || location.pathname + location.search);
    },
    close: () => {
      if (pushed) {
        pushed = false;
        history.back(); // popstate hides it
      } else {
        viewer.hide();
      }
    },
  });
  function open(list, i) {
    if (i < 0) return;
    if (!location.hash) {
      history.pushState(null, "", `${location.pathname}${location.search}#photo=${list[i].id}`);
      pushed = true;
    }
    viewer.show(i, list);
  }
  const fromHash = () => {
    const id = new URLSearchParams(location.hash.slice(1)).get("photo");
    if (id && viewer.has(id)) return viewer.show(viewer.indexOf(id));
    const i = id ? photos.findIndex((p) => p.id === id) : -1;
    if (i >= 0) viewer.show(i, photos);
    else {
      pushed = false;
      viewer.hide();
    }
  };
  window.addEventListener("popstate", fromHash);

  update();
  Promise.resolve(cfg.photos).then((list) => {
    photos = list;
    loaded = true;
    update();
    fromHash();
  });
}

// --- The list of albums --------------------------------------------------------------

async function homePage(root) {
  let me;
  try {
    me = await getJson("/api/albums");
  } catch (e) {
    root.replaceChildren(errorPage(e.message));
    return;
  }
  document.title = me.title;
  const head = siteHead(me.title, me.email);
  if (me.albums.length === 0) {
    root.replaceChildren(head, h("main", { className: "main" }, h("div", { className: "topbar" }, h("h1", {}, "Albums")),
      h("div", { className: "center-fill" },
        h("div", { className: "empty" },
          h("div", { className: "empty-icon" }, icon("album")),
          h("h2", {}, "No albums for you yet"),
          h("p", { className: "lead" }, `Nothing has been shared with ${me.email || "this email address"} yet. ` +
            "If someone sent you a link, check you signed in with the email address they used."),
        ))));
    return;
  }
  const covers = () => h("div", { className: "cover-grid", role: "list" },
    me.albums.map((a) => h("a", { className: "cover-card", role: "listitem", href: `/albums/${a.slug}/` },
      h("div", { className: "cover-img" }, a.cover ? h("img", { src: a.cover, alt: "", loading: "lazy" }) : icon("album")),
      h("strong", {}, a.name),
      h("span", {}, photosText(a.count)),
    )));
  // Every album's photos, to search and map them all at once. A photo in two albums shows once.
  const photos = Promise.all(me.albums.map((a) => getJson(`/albums/${a.slug}/album.json`).then(
    (d) => d.photos.map((p) => ({ ...p, album: a.slug, albumName: a.name, answers: !!d.answers })),
    () => [],
  ))).then((lists) => {
    const seen = new Set();
    return lists.flat().filter((p) => !seen.has(p.id) && seen.add(p.id));
  });
  browse(root, head, {
    heading: "Albums", back: null, note: null, photos, by: "album", covers,
    coverCount: plural(me.albums.length, "album", "albums"), gridLabel: "Albums", backLabel: "Back",
  });
}

function errorPage(message) {
  return h("div", { className: "center-fill" },
    h("div", { className: "empty" }, h("h2", {}, "Couldn't open the albums"), h("p", { className: "lead" }, message),
      h("a", { className: "btn primary", href: "/" }, "Try again")));
}

// --- An album ----------------------------------------------------------------------------

function albumPage(root, data) {
  const { album } = data;
  document.title = `${album.name} · ${data.title}`;
  const who = h("span", { className: "who" });
  getJson("/api/albums").then((me) => { who.textContent = me.email || ""; who.title = me.email || ""; }, () => {});
  const head = siteHead(data.title, "");
  head.querySelector(".spacer").after(who);
  const photos = data.photos.map((p) => ({ ...p, album: album.slug, albumName: album.name, answers: !!data.answers }));
  browse(root, head, {
    heading: album.name,
    back: h("a", { className: "btn ghost icon", href: "/", "aria-label": "All albums", title: "All albums" }, icon("back")),
    note: album.description ? h("p", { className: "note" }, album.description) : null,
    photos, by: "year", covers: null, gridLabel: "Photos", backLabel: "Back to album",
  });
}

// --- Looking at one photo ---------------------------------------------------------------

function makeViewer({ backLabel, showAlbum, onChange, close }) {
  let photos = [];
  let index = null;
  let comparing = false;
  let showDetails = true; // on phones the details sit under the photo
  let el = null;
  let touchX = null;

  const onKey = (e) => {
    if (index === null || e.target.closest?.("input, textarea")) return;
    if (e.key === "ArrowLeft" && index > 0) show(index - 1);
    else if (e.key === "ArrowRight" && index < photos.length - 1) show(index + 1);
    else if (e.key === "Escape") close();
  };

  function hide() {
    if (index === null) return;
    if (el) el.remove();
    el = null;
    index = null;
    document.body.style.overflow = "";
    window.removeEventListener("keydown", onKey);
    onChange(null);
  }

  const indexOf = (id) => photos.findIndex((p) => p.id === id);

  function stage(p) {
    const nav = (dir) => h("button", {
      className: "nav-round", "aria-label": dir < 0 ? "Previous photo" : "Next photo",
      disabled: dir < 0 ? index === 0 : index === photos.length - 1, onclick: () => show(index + dir),
    }, icon(dir < 0 ? "prev" : "next"));
    const area = comparing && p.original ? compare(p) : h("img", { src: p.src, alt: p.title || "Photo" });
    const st = h("div", {
      className: "viewer-stage",
      onclick: (e) => e.target === e.currentTarget && close(),
      ontouchstart: (e) => { touchX = e.touches.length === 1 ? e.touches[0].clientX : null; },
      ontouchend: (e) => {
        if (touchX === null || comparing) return;
        const dx = e.changedTouches[0].clientX - touchX;
        touchX = null;
        if (dx > 60 && index > 0) show(index - 1);
        else if (dx < -60 && index < photos.length - 1) show(index + 1);
      },
    }, nav(-1), area, nav(1));
    return st;
  }

  function details(p) {
    const rows = [];
    rows.push(h("h2", {}, p.title || "Untitled photo"));
    if (p.date) rows.push(h("div", { className: "row-field" }, icon("date"), h("div", {}, h("p", {}, p.date), p.dateAbout && h("p", { className: "muted" }, p.dateAbout))));
    if (p.place) rows.push(h("div", { className: "row-field" }, icon("place"), h("p", {}, p.place)));
    if (p.people.length) {
      rows.push(h("div", { className: "row-field" }, icon("people"),
        h("ul", { className: "chips", "aria-label": "People" }, p.people.map((n) => h("li", { className: "chip" }, n)))));
    }
    if (p.story) rows.push(h("div", {}, h("h3", {}, "Story"), h("p", { className: "story" }, p.story)));
    if (showAlbum && p.album) {
      rows.push(h("div", { className: "row-field" }, icon("album"),
        h("p", {}, "In the album ", h("a", { href: `/albums/${p.album}/#photo=${p.id}` }, p.albumName))));
    }
    if (p.ai) rows.push(h("p", { className: "ai-note" }, icon("ai", "sm"), p.ai));
    if (p.answers) rows.push(askForm(p));
    return h("aside", { className: "details", "aria-label": "About this photo" }, rows);
  }

  function render() {
    const p = photos[index];
    const top = h("div", { className: "viewer-top" },
      h("button", { className: "btn back", onclick: close }, icon("back"), backLabel),
      h("span", { className: "counter" }, `${index + 1} of ${photos.length.toLocaleString()}`),
      h("span", { className: "spacer" }),
      p.original && h("button", {
        className: `btn${comparing ? " active" : ""}`, "aria-pressed": String(comparing),
        title: "Compare with the original scan", onclick: () => { comparing = !comparing; render(); },
      }, icon("compare"), comparing ? "Done comparing" : "Before & after"),
      h("a", { className: "btn icon", href: p.src, download: downloadName(p), "aria-label": "Download", title: "Download" }, icon("download")),
      h("button", {
        className: `btn icon ghost${showDetails ? " active" : ""}`, "aria-label": showDetails ? "Hide details" : "Show details",
        "aria-pressed": String(showDetails), title: "Details", onclick: () => { showDetails = !showDetails; render(); },
      }, icon("details")),
    );
    const strip = h("nav", { className: "filmstrip", "aria-label": "Nearby photos" },
      photos.slice(Math.max(0, index - 6), index + 7).map((q) => {
        const i = photos.indexOf(q);
        return h("button", { "aria-current": String(i === index), "aria-label": q.title || `Photo ${i + 1}`, onclick: () => show(i) },
          h("img", { src: q.thumb, alt: "", loading: "lazy" }));
      }));
    const next = h("div", { className: "viewer", role: "dialog", "aria-modal": "true", "aria-label": p.title || "Photo" },
      h("div", { className: "viewer-main" }, top, stage(p), strip),
      showDetails && details(p));
    if (el) el.replaceWith(next);
    else document.body.append(next);
    el = next;
    // Load the neighbours so flipping through is instant.
    for (const n of [photos[index + 1], photos[index - 1]]) if (n) new Image().src = n.src;
  }

  function show(i, list) {
    if (index === null) {
      window.addEventListener("keydown", onKey);
      document.body.style.overflow = "hidden";
    }
    if (list && list !== photos) {
      photos = list;
      index = null;
    }
    if (i !== index) comparing = false;
    index = i;
    render();
    onChange(photos[i]);
  }

  return { show, hide, has: (id) => indexOf(id) >= 0, indexOf };
}

function downloadName(p) {
  const name = [p.date, p.title].filter(Boolean).join(" ").replace(/[<>:"/\\|?*\u0000-\u001f]/g, "").trim();
  return `${(name || "Family photo").slice(0, 100)}.webp`;
}

/** Before and after, like the app: a slider when the two line up, side by side when the shape changed. */
function compare(p) {
  const area = h("div", { className: "compare-area" });
  const sameShape = Math.abs(p.w / p.h - p.ow / p.oh) < 0.02;
  const fit = (aspect, w, hgt) => {
    const width = Math.min(w, hgt * aspect);
    return { width: Math.floor(width), height: Math.floor(width / aspect) };
  };
  const draw = () => {
    const w = area.clientWidth;
    const hgt = area.clientHeight;
    if (!w || !hgt) return;
    if (!sameShape) {
      const half = (w - 24) / 2;
      area.replaceChildren(...[[p.original, "Original scan", p.ow / p.oh], [p.src, "This version", p.w / p.h]].map(([src, label, a]) => {
        const box = fit(a, half, hgt - 36);
        return h("figure", { style: { width: `${box.width}px`, margin: "0 12px", textAlign: "center" } },
          h("img", { src, alt: label, style: { width: `${box.width}px`, height: `${box.height}px` } }),
          h("figcaption", { style: { color: "var(--stage-muted)", fontSize: "0.88rem", marginTop: "0.5rem" } }, label));
      }));
      return;
    }
    const box = fit(p.w / p.h, w, hgt);
    const before = h("img", { className: "compare-before", src: p.original, alt: "Original scan", draggable: false });
    const line = h("div", { className: "compare-line" }, h("span", {}, icon("compare", "sm")));
    const setSplit = (v) => {
      before.style.clipPath = `inset(0 ${100 - v}% 0 0)`;
      line.style.left = `${v}%`;
    };
    const range = h("input", {
      type: "range", min: "0", max: "100", value: "50", "aria-label": "Slide to compare with the original scan",
      oninput: (e) => setSplit(Number(e.target.value)),
    });
    area.replaceChildren(h("div", { className: "compare-frame", style: { width: `${box.width}px`, height: `${box.height}px` } },
      h("img", { src: p.src, alt: "This version", draggable: false }), before, line,
      h("span", { className: "compare-tag left" }, "Original scan"), h("span", { className: "compare-tag right" }, "This version"), range));
    setSplit(50);
  };
  new ResizeObserver(draw).observe(area);
  return area;
}

/** "Do you know anything about this photo?": goes to whoever shared the album. */
function askForm(p) {
  const field = (name, label, placeholder, multi) => h("label", {}, label,
    multi ? h("textarea", { name, rows: 3, maxLength: 2000, placeholder })
          : h("input", { type: "text", name, maxLength: 300, placeholder }));
  const status = h("p", { role: "status" });
  const send = h("button", { className: "btn primary small", type: "submit" }, icon("send", "sm"), "Send");
  const form = h("form", {
    className: "ask",
    onsubmit: async (e) => {
      e.preventDefault();
      const fd = new FormData(form);
      const answer = Object.fromEntries(["who", "when", "place", "story"].map((k) => [k, String(fd.get(k) || "").trim()]));
      if (!Object.values(answer).some(Boolean)) {
        status.className = "bad";
        status.textContent = "Write something first: who, when, where, or a story.";
        return;
      }
      send.disabled = true;
      status.className = "muted";
      status.textContent = "Sending…";
      try {
        await getJson("/api/answers", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ album: p.album, photo: p.id, ...answer }),
        });
        form.reset();
        status.className = "sent";
        status.textContent = "Thank you! It's been sent.";
      } catch (err) {
        status.className = "bad";
        status.textContent = err.message;
      } finally {
        send.disabled = false;
      }
    },
  },
    h("h3", {}, "Do you know anything about this photo?"),
    h("p", {}, "Who's in it, when or where it was taken, or a story. It goes to whoever shared this album."),
    field("who", "Who's in it?", "Like “Aunt Ruth on the left”"),
    field("when", "When was it taken?", "Like “summer 1958”"),
    field("place", "Where?", "Like “the lake house”"),
    field("story", "A story or memory", "", true),
    h("div", { className: "actions" }, send),
    status,
  );
  return form;
}

// --- Start ----------------------------------------------------------------------------

const root = document.getElementById("site");
const albumData = document.getElementById("album-data");
if (albumData) {
  albumPage(root, JSON.parse(albumData.textContent));
} else {
  homePage(root);
}
