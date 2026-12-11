import { useEffect, useState } from "react";
import { previewUrl, type Facets, type LastChange, type PhotoDetail, type PhotoSummary } from "../api";
import DetailsPanel from "./DetailsPanel";

interface Props {
  photos: PhotoSummary[];
  index: number;
  facets: Facets | null;
  reloadKey: number;
  lastChange: LastChange | null;
  onIndexChange: (index: number) => void;
  onClose: () => void;
  onSaved: (detail: PhotoDetail) => void;
  onUndo: () => void;
}

const isTyping = (target: EventTarget | null) =>
  target instanceof HTMLElement &&
  (target.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName));

export default function Viewer(props: Props) {
  const { photos, index, onIndexChange, onClose } = props;
  const photo = photos[index];
  const hasPrev = index > 0;
  const hasNext = index < photos.length - 1;
  const [showDetails, setShowDetails] = useState(() => localStorage.getItem("showDetails") !== "0");

  useEffect(() => localStorage.setItem("showDetails", showDetails ? "1" : "0"), [showDetails]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        if (isTyping(e.target)) (e.target as HTMLElement).blur();
        else onClose();
        return;
      }
      if (isTyping(e.target)) return;
      if (e.key === "ArrowLeft" && hasPrev) onIndexChange(index - 1);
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
        <div className="viewer-actions">
          {props.lastChange && (
            <button className="btn dark undo" onClick={props.onUndo} title={`Undo: ${props.lastChange.summary}`}>
              ↶ Undo
            </button>
          )}
          <button className="btn dark" onClick={() => setShowDetails((s) => !s)}>
            {showDetails ? "Hide Details" : "Show Details"}
          </button>
          <button className="btn" onClick={onClose}>Close</button>
        </div>
      </div>
      <div className="viewer-body">
        <div className="viewer-stage" onClick={(e) => e.target === e.currentTarget && onClose()}>
          <button className="nav prev" disabled={!hasPrev} onClick={() => onIndexChange(index - 1)} aria-label="Previous photo">‹</button>
          <img key={photo.id} src={previewUrl(photo)} alt={photo.title || photo.filename} />
          <button className="nav next" disabled={!hasNext} onClick={() => onIndexChange(index + 1)} aria-label="Next photo">›</button>
        </div>
        {showDetails && (
          <DetailsPanel photoId={photo.id} facets={props.facets} reloadKey={props.reloadKey} onSaved={props.onSaved} />
        )}
      </div>
    </div>
  );
}
