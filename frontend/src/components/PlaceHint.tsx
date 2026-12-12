import { useEffect, useState } from "react";
import { Check, MapPin, X } from "lucide-react";
import { placesApi, placeWhy, type MapPoint, type PhotoPlaceSuggestion } from "../api";

interface Props {
  photoId: number;
  unplaced: boolean; // no place written and none on the map
  onAccept: (name: string, point: MapPoint | null) => void;
}

/** "Taken at Lake Erie?" for a photo with no place, when other photos point there. */
export default function PlaceHint({ photoId, unplaced, onAccept }: Props) {
  const [hint, setHint] = useState<PhotoPlaceSuggestion | null>(null);

  useEffect(() => {
    setHint(null);
    if (!unplaced) return;
    let cancelled = false;
    placesApi.ofPhoto(photoId).then((r) => !cancelled && setHint(r.suggestion), () => undefined);
    return () => {
      cancelled = true;
    };
  }, [photoId, unplaced]);

  if (!hint || !unplaced) return null;
  return (
    <div className="place-hint" role="group" aria-label={`Suggested place: ${hint.name}`}>
      <MapPin size={18} aria-hidden="true" />
      <div>
        <strong>Taken at {hint.name}?</strong>
        <span>{placeWhy(hint.why, hint.name)}</span>
      </div>
      <button className="face-yes" aria-label={`Yes, taken at ${hint.name}`} title="Yes"
              onClick={() => {
                setHint(null);
                onAccept(hint.name, hint.point);
              }}>
        <Check size={16} strokeWidth={3} aria-hidden="true" />
      </button>
      <button className="face-x" aria-label={`No, not taken at ${hint.name}`} title="No"
              onClick={() => {
                setHint(null);
                void placesApi.reject(photoId, hint.key);
              }}>
        <X size={16} aria-hidden="true" />
      </button>
    </div>
  );
}
