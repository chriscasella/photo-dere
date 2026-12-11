import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { useVirtualizer } from "@tanstack/react-virtual";
import { thumbUrl, type PhotoSummary } from "../api";

interface Props {
  photos: PhotoSummary[];
  tileSize: number;
  selectMode: boolean;
  selected: Set<number>;
  onTileClick: (index: number, e: React.MouseEvent) => void;
}

const GAP = 14;
const CAPTION = 30;

function useWidth(ref: React.RefObject<HTMLElement | null>) {
  const [width, setWidth] = useState(0);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver(([entry]) => setWidth(entry.contentRect.width));
    ro.observe(el);
    setWidth(el.clientWidth);
    return () => ro.disconnect();
  }, [ref]);
  return width;
}

export default function PhotoGrid({ photos, tileSize, selectMode, selected, onTileClick }: Props) {
  const scrollRef = useRef<HTMLDivElement>(null);
  const innerRef = useRef<HTMLDivElement>(null);
  const width = useWidth(innerRef);

  const columns = Math.max(1, Math.floor((width + GAP) / (tileSize + GAP)));
  const cell = width > 0 ? (width - GAP * (columns - 1)) / columns : tileSize;
  const rowHeight = cell + CAPTION + GAP;
  const rowCount = Math.ceil(photos.length / columns);

  const virtualizer = useVirtualizer({
    count: rowCount,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => rowHeight,
    overscan: 3,
  });

  useEffect(() => {
    virtualizer.measure();
  }, [rowHeight, virtualizer]);

  return (
    <div className="grid-scroll" ref={scrollRef}>
      <div className="grid-inner" ref={innerRef}>
        <div style={{ height: virtualizer.getTotalSize(), position: "relative" }}>
          {virtualizer.getVirtualItems().map((row) => {
            const start = row.index * columns;
            const items = photos.slice(start, start + columns);
            return (
              <div
                key={row.key}
                className="grid-row"
                style={{
                  transform: `translateY(${row.start}px)`,
                  gridTemplateColumns: `repeat(${columns}, ${cell}px)`,
                  gap: GAP,
                }}
              >
                {items.map((p, i) => {
                  const isSelected = selected.has(p.id);
                  return (
                    <button
                      key={p.id}
                      className={`tile${isSelected ? " selected" : ""}`}
                      onClick={(e) => onTileClick(start + i, e)}
                      title={p.title || p.filename}
                      aria-pressed={selectMode ? isSelected : undefined}
                    >
                      <div className="tile-image" style={{ height: cell }}>
                        <img src={thumbUrl(p)} alt={p.title || p.filename} loading="lazy" decoding="async" draggable={false} />
                        {selectMode && <span className="tile-check" aria-hidden="true">{isSelected ? "✓" : ""}</span>}
                      </div>
                      <div className="tile-caption">{p.title || p.date || " "}</div>
                    </button>
                  );
                })}
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}
