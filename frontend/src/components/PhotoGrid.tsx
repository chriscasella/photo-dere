import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { useVirtualizer } from "@tanstack/react-virtual";
import { Check } from "lucide-react";
import { thumbUrl, type PhotoSummary } from "../api";

export type Grouping = "year" | "added" | "none";

interface Props {
  photos: PhotoSummary[];
  rowHeight: number; // target height of a row of photos
  grouping: Grouping;
  selecting: boolean; // a click selects instead of opening
  selected: Set<number>;
  onOpen: (index: number) => void;
  onToggle: (index: number, e: React.MouseEvent) => void;
}

const GAP = 6;
const HEAD = 62;

interface Group {
  key: string;
  label: string;
  meta: string;
  decade: number | null;
  start: number; // index of its first photo
  count: number;
}

type Item =
  | { kind: "head"; group: Group }
  | { kind: "row"; tiles: { index: number; width: number }[]; height: number };

const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];

function groupsOf(photos: PhotoSummary[], grouping: Grouping): Group[] {
  if (grouping === "none") return [{ key: "all", label: "", meta: "", decade: null, start: 0, count: photos.length }];
  const groups: Group[] = [];
  photos.forEach((p, i) => {
    let key: string, label: string, decade: number | null = null;
    if (grouping === "year") {
      key = p.year === null ? "unknown" : String(p.year);
      label = p.year === null ? "Date unknown" : String(p.year);
      decade = p.year === null ? null : Math.floor(p.year / 10) * 10;
    } else {
      key = p.added.slice(0, 7);
      const [y, m] = key.split("-").map(Number);
      label = `Added ${MONTHS[(m || 1) - 1]} ${y}`;
    }
    const last = groups[groups.length - 1];
    if (last && last.key === key) last.count++;
    else groups.push({ key, label, meta: "", decade, start: i, count: 1 });
  });
  for (const g of groups) {
    g.meta = `${g.count.toLocaleString()} ${g.count === 1 ? "photo" : "photos"}`;
    if (g.key === "unknown") g.meta += " · add a date to place them in time";
  }
  return groups;
}

const aspect = (p: PhotoSummary) => (p.w && p.h ? Math.min(3, Math.max(0.33, p.w / p.h)) : 1.33);

/** Lay photos out in rows that fill the width exactly, each photo at its own shape. */
function justify(photos: PhotoSummary[], start: number, count: number, width: number, target: number) {
  const rows: Item[] = [];
  let row: number[] = [];
  let sum = 0;
  const flush = (last: boolean) => {
    if (!row.length) return;
    const gaps = GAP * (row.length - 1);
    let h = (width - gaps) / sum;
    if (last && h > target) h = target; // the last row keeps its size instead of stretching
    h = Math.min(h, target * 1.6);
    rows.push({ kind: "row", height: Math.round(h), tiles: row.map((i) => ({ index: i, width: Math.floor(aspect(photos[i]) * h) })) });
    row = [];
    sum = 0;
  };
  for (let i = start; i < start + count; i++) {
    row.push(i);
    sum += aspect(photos[i]);
    if (sum * target + GAP * (row.length - 1) >= width) flush(false);
  }
  flush(true);
  return rows;
}

function useWidth(ref: React.RefObject<HTMLElement | null>) {
  const [width, setWidth] = useState(0);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver(([entry]) => setWidth(entry.contentRect.width));
    ro.observe(el);
    const cs = getComputedStyle(el);
    setWidth(el.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight));
    return () => ro.disconnect();
  }, [ref]);
  return width;
}

export default function PhotoGrid({ photos, rowHeight, grouping, selecting, selected, onOpen, onToggle }: Props) {
  const scrollRef = useRef<HTMLDivElement>(null);
  const innerRef = useRef<HTMLDivElement>(null);
  const width = Math.max(200, useWidth(innerRef)); // inside the side padding

  const groups = useMemo(() => groupsOf(photos, grouping), [photos, grouping]);
  const items = useMemo(() => {
    const out: Item[] = [];
    for (const g of groups) {
      if (grouping !== "none") out.push({ kind: "head", group: g });
      out.push(...justify(photos, g.start, g.count, width, rowHeight));
    }
    return out;
  }, [groups, photos, width, rowHeight, grouping]);

  const virtualizer = useVirtualizer({
    count: items.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: (i) => (items[i].kind === "head" ? HEAD : (items[i] as { height: number }).height + GAP),
    overscan: 4,
  });
  useEffect(() => virtualizer.measure(), [items, virtualizer]);

  // Decades to jump between, beside the photos.
  const decades = useMemo(() => {
    if (grouping !== "year") return [];
    const seen = new Map<string, number>();
    items.forEach((it, i) => {
      if (it.kind !== "head") return;
      const label = it.group.decade === null ? "?" : String(it.group.decade);
      if (!seen.has(label)) seen.set(label, i);
    });
    return [...seen.entries()];
  }, [items, grouping]);
  const firstVisible = virtualizer.getVirtualItems()[0]?.index ?? 0;
  const currentDecade = decades.filter(([, i]) => i <= firstVisible + 1).pop()?.[0];

  return (
    <div className={`grid-wrap${selecting ? " selecting" : ""}`}>
      <div className="grid-scroll" ref={scrollRef}>
        <div className="grid-inner" ref={innerRef} style={{ height: virtualizer.getTotalSize() + 112 }}>
          {virtualizer.getVirtualItems().map((v) => {
            const it = items[v.index];
            return (
              <div key={v.key} className="grid-item" style={{ transform: `translateY(${v.start}px)` }}>
                {it.kind === "head" ? (
                  <div className="group-head">
                    <h2>{it.group.label}</h2>
                    <span>{it.group.meta}</span>
                  </div>
                ) : (
                  <div className="grid-row" style={{ height: it.height }}>
                    {it.tiles.map(({ index, width: w }) => {
                      const p = photos[index];
                      const isSelected = selected.has(p.id);
                      const name = p.title || p.filename;
                      return (
                        <div key={p.id} className={`tile${isSelected ? " selected" : ""}`} style={{ width: w, height: it.height }}>
                          <button
                            className="tile-open"
                            aria-label={selecting ? `${isSelected ? "Deselect" : "Select"} ${name}` : `Open ${name}`}
                            aria-pressed={selecting ? isSelected : undefined}
                            onClick={(e) => (selecting ? onToggle(index, e) : onOpen(index))}
                            title={name}
                          >
                            <img src={thumbUrl(p)} alt="" loading="lazy" decoding="async" draggable={false} />
                          </button>
                          <div className="tile-cap" aria-hidden="true">
                            {name}
                            {p.date && <small>{p.date}</small>}
                          </div>
                          <button
                            className="tile-check"
                            aria-label={`${isSelected ? "Deselect" : "Select"} ${name}`}
                            aria-pressed={isSelected}
                            tabIndex={selecting ? -1 : 0}
                            onClick={(e) => onToggle(index, e)}
                          >
                            {isSelected && <Check size={16} strokeWidth={3} aria-hidden="true" />}
                          </button>
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      </div>
      {decades.length > 1 && (
        <nav className="scrubber" aria-label="Jump to a decade">
          {decades.map(([label, i]) => (
            <button
              key={label}
              aria-current={label === currentDecade}
              aria-label={label === "?" ? "Photos without a date" : `${label}s`}
              onClick={() => virtualizer.scrollToIndex(i, { align: "start" })}
            >
              {label === "?" ? "?" : label}
            </button>
          ))}
        </nav>
      )}
    </div>
  );
}
