import { useLayoutEffect, useRef, useState } from "react";

interface Props {
  beforeSrc: string;
  afterSrc: string;
  sameShape: boolean; // same proportions: slide one over the other; otherwise side by side
  beforeLabel?: string;
}

const SIDE_GAP = 24; // px between the two pictures side by side
const CAPTION = 36; // px reserved under each side-by-side picture for its caption

/** The largest box of the given proportions that fits in w × h. */
function fit(aspect: number | undefined, w: number, h: number) {
  if (!aspect || w <= 0 || h <= 0) return null;
  const width = Math.min(w, h * aspect);
  return { width: Math.floor(width), height: Math.floor(width / aspect) };
}

/** Before/after comparison. A slider when the two line up, side by side when
 *  cropping or turning changed the shape.
 *
 *  Sizes are worked out here from the space actually available, never left to
 *  CSS: for the slider, both pictures are drawn into one box of exactly the
 *  same size so every point lines up as the handle moves. */
export default function CompareView({ beforeSrc, afterSrc, sameShape, beforeLabel = "Original scan" }: Props) {
  const [split, setSplit] = useState(50);
  const area = useRef<HTMLDivElement>(null);
  const [space, setSpace] = useState({ w: 0, h: 0 });
  // Proportions of each picture once it has loaded, by address.
  const [aspects, setAspects] = useState<Record<string, number>>({});

  useLayoutEffect(() => {
    const el = area.current;
    if (!el) return;
    const measure = () => setSpace({ w: el.clientWidth, h: el.clientHeight });
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, [sameShape]);

  const learn = (src: string) => (e: React.SyntheticEvent<HTMLImageElement>) => {
    const { naturalWidth: w, naturalHeight: h } = e.currentTarget;
    if (w && h) setAspects((a) => (a[src] === w / h ? a : { ...a, [src]: w / h }));
  };

  if (!sameShape) {
    const half = (space.w - SIDE_GAP) / 2;
    const sides = [
      { src: beforeSrc, label: beforeLabel },
      { src: afterSrc, label: "This version" },
    ];
    return (
      <div className="compare-area compare-side" ref={area}>
        {sides.map(({ src, label }) => {
          const box = fit(aspects[src], half, space.h - CAPTION);
          return (
            <figure key={label} style={box ? { width: box.width } : { visibility: "hidden" }}>
              <img src={src} alt={label} onLoad={learn(src)} style={box ?? undefined} />
              <figcaption>{label}</figcaption>
            </figure>
          );
        })}
      </div>
    );
  }

  const box = fit(aspects[afterSrc], space.w, space.h);
  return (
    <div className="compare-area compare-slider" ref={area}>
      <div className="compare-frame" style={box ?? { visibility: "hidden", width: 1, height: 1 }}>
        <img src={afterSrc} alt="This version" draggable={false} onLoad={learn(afterSrc)} />
        <img
          className="compare-before"
          src={beforeSrc}
          alt={beforeLabel}
          draggable={false}
          style={{ clipPath: `inset(0 ${100 - split}% 0 0)` }}
        />
        <div className="compare-line" style={{ left: `${split}%` }} aria-hidden="true">
          <span>⟷</span>
        </div>
        <span className="compare-tag left">{beforeLabel === "Original scan" ? "Original" : beforeLabel}</span>
        <span className="compare-tag right">This version</span>
        <input
          type="range"
          min={0}
          max={100}
          step={0.5}
          value={split}
          onChange={(e) => setSplit(Number(e.target.value))}
          aria-label="Slide to compare the original with this version"
        />
      </div>
    </div>
  );
}
