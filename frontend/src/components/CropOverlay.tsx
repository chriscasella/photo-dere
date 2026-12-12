import { useRef } from "react";

export type Rect = [number, number, number, number]; // x, y, w, h as 0–1 fractions

interface Props {
  rect: Rect;
  onChange: (rect: Rect) => void;
}

type Handle = "move" | "n" | "s" | "e" | "w" | "ne" | "nw" | "se" | "sw";
const HANDLES: Handle[] = ["nw", "n", "ne", "e", "se", "s", "sw", "w"];
const MIN = 0.05;

const clamp = (v: number, lo: number, hi: number) => Math.min(Math.max(v, lo), hi);

/** Crop box drawn over the photo. Coordinates are fractions of the photo,
 *  so it works at any display size. */
export default function CropOverlay({ rect, onChange }: Props) {
  const boxRef = useRef<HTMLDivElement>(null);
  const drag = useRef<{ handle: Handle; start: Rect; x: number; y: number } | null>(null);

  function onPointerDown(handle: Handle, e: React.PointerEvent) {
    e.preventDefault();
    e.stopPropagation();
    (e.target as HTMLElement).setPointerCapture(e.pointerId);
    drag.current = { handle, start: rect, x: e.clientX, y: e.clientY };
  }

  function onPointerMove(e: React.PointerEvent) {
    const d = drag.current;
    const box = boxRef.current?.getBoundingClientRect();
    if (!d || !box) return;
    const dx = (e.clientX - d.x) / box.width;
    const dy = (e.clientY - d.y) / box.height;
    let [x, y, w, h] = d.start;
    const right = x + w;
    const bottom = y + h;
    if (d.handle === "move") {
      x = clamp(x + dx, 0, 1 - w);
      y = clamp(y + dy, 0, 1 - h);
    } else {
      if (d.handle.includes("w")) {
        x = clamp(x + dx, 0, right - MIN);
        w = right - x;
      }
      if (d.handle.includes("e")) w = clamp(w + dx, MIN, 1 - x);
      if (d.handle.includes("n")) {
        y = clamp(y + dy, 0, bottom - MIN);
        h = bottom - y;
      }
      if (d.handle.includes("s")) h = clamp(h + dy, MIN, 1 - y);
    }
    onChange([x, y, w, h]);
  }

  function onKeyDown(e: React.KeyboardEvent) {
    const step = e.shiftKey ? 0.05 : 0.01;
    const [x, y, w, h] = rect;
    const moves: Record<string, Rect> = {
      ArrowLeft: [clamp(x - step, 0, 1 - w), y, w, h],
      ArrowRight: [clamp(x + step, 0, 1 - w), y, w, h],
      ArrowUp: [x, clamp(y - step, 0, 1 - h), w, h],
      ArrowDown: [x, clamp(y + step, 0, 1 - h), w, h],
    };
    if (moves[e.key]) {
      e.preventDefault();
      onChange(moves[e.key]);
    }
  }

  const [x, y, w, h] = rect;
  return (
    <div className="crop-layer" ref={boxRef} onPointerMove={onPointerMove} onPointerUp={() => (drag.current = null)}>
      <div
        className="crop-rect"
        style={{ left: `${x * 100}%`, top: `${y * 100}%`, width: `${w * 100}%`, height: `${h * 100}%` }}
        onPointerDown={(e) => onPointerDown("move", e)}
        tabIndex={0}
        role="group"
        aria-label="Crop area. Drag to move, drag the edges to resize, or use the arrow keys."
        onKeyDown={onKeyDown}
      >
        <div className="crop-grid" />
        {HANDLES.map((hd) => (
          <div key={hd} className={`crop-handle ${hd}`} onPointerDown={(e) => onPointerDown(hd, e)} />
        ))}
      </div>
    </div>
  );
}
