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
  const body = me.albums.length === 0
    ? h("div", { className: "center-fill" },
        h("div", { className: "empty" },
          h("div", { className: "empty-icon" }, icon("album")),
          h("h2", {}, "No albums for you yet"),
          h("p", { className: "lead" }, `Nothing has been shared with ${me.email || "this email address"} yet. ` +
            "If someone sent you a link, check you signed in with the email address they used."),
        ))
    : h("div", { className: "cover-grid", role: "list" },
        me.albums.map((a) => h("a", { className: "cover-card", role: "listitem", href: `/albums/${a.slug}/` },
          h("div", { className: "cover-img" }, a.cover ? h("img", { src: a.cover, alt: "", loading: "lazy" }) : icon("album")),
          h("strong", {}, a.name),
          h("span", {}, photosText(a.count)),
        )));
  root.replaceChildren(
    siteHead(me.title, me.email),
    h("main", { className: "main" }, h("div", { className: "topbar" }, h("h1", {}, "Albums")), body),
  );
}

function errorPage(message) {
  return h("div", { className: "center-fill" },
    h("div", { className: "empty" }, h("h2", {}, "Couldn't open the albums"), h("p", { className: "lead" }, message),
      h("a", { className: "btn primary", href: "/" }, "Try again")));
}

// --- An album: photos in rows, grouped by year -----------------------------------------

const GAP = 6;
const aspectOf = (p) => (p.w && p.h ? Math.min(3, Math.max(0.33, p.w / p.h)) : 1.33);

function groupsOf(photos) {
  const groups = [];
  photos.forEach((p, i) => {
    const key = p.year === null ? "unknown" : String(p.year);
    const last = groups[groups.length - 1];
    if (last && last.key === key) last.items.push(i);
    else groups.push({ key, label: p.year === null ? "Date unknown" : String(p.year), items: [i] });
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

function albumPage(root, data) {
  const { album, photos } = data;
  document.title = `${album.name} · ${data.title}`;
  const who = h("span", { className: "who" });
  getJson("/api/albums").then((me) => { who.textContent = me.email || ""; who.title = me.email || ""; }, () => {});
  const head = siteHead(data.title, "");
  head.querySelector(".spacer").after(who);

  const grid = h("div", { className: "grid-inner" });
  const groups = groupsOf(photos);
  const showGroups = groups.length > 1 || groups[0]?.key !== "unknown";
  let lastWidth = 0;
  const layout = () => {
    const width = grid.clientWidth - parseFloat(getComputedStyle(grid).paddingLeft) * 2;
    if (!width || Math.abs(width - lastWidth) < 1) return;
    lastWidth = width;
    const target = width < 500 ? 140 : width < 900 ? 180 : 220;
    grid.replaceChildren(...groups.flatMap((g) => [
      showGroups && h("div", { className: "group-head" }, h("h2", {}, g.label), h("span", {}, photosText(g.items.length))),
      ...justify(photos, g.items, width, target).map((r) => h("div", { className: "grid-row", style: { height: `${r.height}px` } },
        r.tiles.map(({ i, width: w }) => {
          const p = photos[i];
          return h("div", { className: "tile", style: { width: `${w}px` } },
            h("button", { className: "tile-open", "aria-label": p.title || p.date || `Photo ${i + 1}`, onclick: () => openViewer(i) },
              h("img", { src: p.thumb, alt: "", loading: "lazy", decoding: "async" })),
            (p.title || p.date) && h("div", { className: "tile-cap" }, p.title || p.date, p.title && p.date && h("small", {}, p.date)),
          );
        }))),
    ].filter(Boolean)));
  };

  root.replaceChildren(
    head,
    h("main", { className: "main" },
      h("div", { className: "topbar" },
        h("a", { className: "btn ghost icon", href: "/", "aria-label": "All albums", title: "All albums" }, icon("back")),
        h("h1", {}, album.name)),
      album.description && h("p", { className: "note" }, album.description),
      h("div", { className: "filterbar" }, h("span", { className: "count-text" }, photosText(photos.length))),
      photos.length ? grid : h("div", { className: "center-fill" }, h("div", { className: "empty" }, h("h2", {}, "This album is empty"))),
    ),
  );
  new ResizeObserver(layout).observe(grid);
  layout();

  // Each photo has its own address (…#photo=…), so the browser's Back button closes it and links can be shared.
  let pushed = false; // opening a photo added a history entry: Back takes it away again
  const viewer = makeViewer(data, (i) => {
    const hash = i === null ? "" : `#photo=${photos[i].id}`;
    if (location.hash !== hash) history.replaceState(null, "", hash || location.pathname);
  }, () => {
    if (pushed) {
      pushed = false;
      history.back(); // popstate hides it
    } else {
      viewer.hide();
    }
  });
  function openViewer(i) {
    if (!location.hash) {
      history.pushState(null, "", `#photo=${photos[i].id}`);
      pushed = true;
    }
    viewer.show(i);
  }
  const fromHash = () => {
    const id = new URLSearchParams(location.hash.slice(1)).get("photo");
    const i = photos.findIndex((p) => p.id === id);
    if (i >= 0) viewer.show(i);
    else {
      pushed = false;
      viewer.hide();
    }
  };
  window.addEventListener("popstate", fromHash);
  fromHash();
}

// --- Looking at one photo ---------------------------------------------------------------

function makeViewer(data, onChange, close) {
  const { photos } = data;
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
    if (p.ai) rows.push(h("p", { className: "ai-note" }, icon("ai", "sm"), p.ai));
    if (data.answers) rows.push(askForm(p));
    return h("aside", { className: "details", "aria-label": "About this photo" }, rows);
  }

  function render() {
    const p = photos[index];
    const top = h("div", { className: "viewer-top" },
      h("button", { className: "btn back", onclick: close }, icon("back"), "Back to album"),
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

  function show(i) {
    if (index === null) {
      window.addEventListener("keydown", onKey);
      document.body.style.overflow = "hidden";
    }
    if (i !== index) comparing = false;
    index = i;
    render();
    onChange(i);
  }

  return { show, hide };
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
          body: JSON.stringify({ album: window.ALBUM_SLUG, photo: p.id, ...answer }),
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
  const data = JSON.parse(albumData.textContent);
  window.ALBUM_SLUG = data.album.slug;
  albumPage(root, data);
} else {
  homePage(root);
}
