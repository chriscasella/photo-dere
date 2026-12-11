import { useEffect } from "react";
import { previewUrl, type PhotoSummary } from "../api";

interface Props {
  photos: PhotoSummary[];
  index: number;
  onIndexChange: (index: number) => void;
  onClose: () => void;
}

export default function Viewer({ photos, index, onIndexChange, onClose }: Props) {
  const photo = photos[index];
  const hasPrev = index > 0;
  const hasNext = index < photos.length - 1;

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
      else if (e.key === "ArrowLeft" && hasPrev) onIndexChange(index - 1);
      else if (e.key === "ArrowRight" && hasNext) onIndexChange(index + 1);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [index, hasPrev, hasNext, onIndexChange, onClose]);

  // Warm the cache for the neighbours so paging feels instant.
  useEffect(() => {
    for (const n of [photos[index - 1], photos[index + 1]]) {
      if (n) new Image().src = previewUrl(n);
    }
  }, [photos, index]);

  return (
    <div className="viewer" role="dialog" aria-modal="true" aria-label="Photo viewer">
      <div className="viewer-top">
        <div className="viewer-title">
          <strong>{photo.title || photo.filename}</strong>
          <span>
            {photo.date && `${photo.date} · `}Photo {index + 1} of {photos.length.toLocaleString()}
          </span>
        </div>
        <button className="btn" onClick={onClose}>Close</button>
      </div>
      <div className="viewer-stage" onClick={(e) => e.target === e.currentTarget && onClose()}>
        <button className="nav prev" disabled={!hasPrev} onClick={() => onIndexChange(index - 1)} aria-label="Previous photo">‹</button>
        <img key={photo.id} src={previewUrl(photo)} alt={photo.title || photo.filename} />
        <button className="nav next" disabled={!hasNext} onClick={() => onIndexChange(index + 1)} aria-label="Next photo">›</button>
      </div>
    </div>
  );
}
