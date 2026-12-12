import { useState } from "react";

interface Props {
  beforeSrc: string;
  afterSrc: string;
  sameShape: boolean; // same proportions: slide one over the other; otherwise side by side
  beforeLabel?: string;
}

/** Before/after comparison. A slider when the two line up, side by side when
 *  cropping or turning changed the shape. */
export default function CompareView({ beforeSrc, afterSrc, sameShape, beforeLabel = "Original scan" }: Props) {
  const [split, setSplit] = useState(50);

  if (!sameShape) {
    return (
      <div className="compare-side">
        <figure>
          <img src={beforeSrc} alt={beforeLabel} />
          <figcaption>{beforeLabel}</figcaption>
        </figure>
        <figure>
          <img src={afterSrc} alt="This version" />
          <figcaption>This version</figcaption>
        </figure>
      </div>
    );
  }

  return (
    <div className="compare-slider">
      <div className="compare-frame">
        <img src={afterSrc} alt="This version" draggable={false} />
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
