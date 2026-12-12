import { useCallback, useEffect, useState } from "react";
import { MapPin, Mountain } from "lucide-react";
import { placesApi, thumbUrl, type Facets, type PlaceGroup, type PlacesOverview } from "../api";
import PlaceReview, { type PlaceReviewTarget } from "./PlaceReview";

interface Props {
  facets: Facets | null;
  onOpenPlace: (name: string) => void;
  onOpenSettings: () => void;
  onPlaced: (summary: string) => void; // places changed: refresh photos and the map
}

const GROUPS_SHOWN = 12;
const photos = (n: number) => `${n.toLocaleString()} ${n === 1 ? "photo" : "photos"}`;

/** Every place written on photos, the photos that might also be from there,
 *  and photos from one place no one has named yet. */
export default function PlacesView({ facets, onOpenPlace, onOpenSettings, onPlaced }: Props) {
  const [overview, setOverview] = useState<PlacesOverview | null>(null);
  const [groups, setGroups] = useState<PlaceGroup[]>([]);
  const [review, setReview] = useState<PlaceReviewTarget | null>(null);
  const [allGroups, setAllGroups] = useState(false);

  const load = useCallback(() => {
    placesApi.overview().then(setOverview, () => undefined);
    placesApi.groups().then((r) => setGroups(r.groups), () => undefined);
  }, []);

  useEffect(load, [load, facets]);
  useEffect(() => {
    if (!overview?.scanning) return;
    const id = window.setInterval(load, 4000);
    return () => window.clearInterval(id);
  }, [overview?.scanning, load]);

  const known = overview?.places ?? [];
  const shownGroups = allGroups ? groups : groups.slice(0, GROUPS_SHOWN);

  let banner = null;
  if (overview?.scanning) {
    const done = overview.installed ? overview.looked : overview.hashed;
    const pct = overview.photos ? Math.round((done / overview.photos) * 100) : 0;
    banner = (
      <div className="faces-banner" aria-live="polite">
        <Mountain size={22} aria-hidden="true" />
        <div>
          <strong>Looking at your photos</strong>
          <p>{done.toLocaleString()} of {photos(overview.photos)} looked at. You can keep using the app meanwhile.</p>
        </div>
        <div className="progress" role="progressbar" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}
             aria-label="Looking at your photos">
          <div className="progress-fill" style={{ width: `${pct}%` }} />
        </div>
      </div>
    );
  } else if (overview && !overview.installed && overview.photos > 0) {
    banner = (
      <div className="faces-banner">
        <Mountain size={22} aria-hidden="true" />
        <div>
          <strong>Spot photos from the same place</strong>
          <p>
            Places are already suggested from copies of a photo, photos taken the same day and photos from the same
            folder. Add the Places pack and photos that look like the same house, yard or beach are suggested too.
          </p>
        </div>
        <button className="btn" onClick={onOpenSettings}>Set up…</button>
      </div>
    );
  } else if (overview && (overview.installed ? overview.looked : overview.hashed) < overview.photos) {
    banner = (
      <div className="faces-banner">
        <Mountain size={22} aria-hidden="true" />
        <div>
          <strong>Some photos haven't been looked at yet</strong>
          <p>Looking at photos was stopped before it finished.</p>
        </div>
        <button className="btn" onClick={() => placesApi.scan().then(load, () => undefined)}>Look at them</button>
      </div>
    );
  }

  const dialog = review && (
    <PlaceReview
      target={review}
      known={known}
      onClose={() => setReview(null)}
      onPlaced={(summary) => {
        setReview(null);
        onPlaced(summary);
        load();
      }}
    />
  );

  if (overview && known.length === 0 && groups.length === 0) {
    return (
      <>
        {banner}
        <div className="center-fill">
          <div className="empty">
            <div className="empty-icon"><MapPin size={30} aria-hidden="true" /></div>
            <h2>No places yet</h2>
            <p className="lead">
              Open a photo and fill in “Where was it taken?”. Once a place is on a few photos, other photos from
              there are suggested here.
            </p>
          </div>
        </div>
        {dialog}
      </>
    );
  }

  return (
    <>
      {banner}
      <div className="people-page">
        {known.length > 0 && (
          <section aria-labelledby="places-heading">
            {groups.length > 0 && <div className="people-head"><h2 id="places-heading">Named</h2></div>}
            <div className="cover-grid" role="list" aria-label={groups.length > 0 ? undefined : "Places"}>
              {known.map((p) => (
                <div key={p.key} role="listitem" className="person-card">
                  <button className="cover-card" onClick={() => onOpenPlace(p.name)}>
                    <div className="cover-img"><img src={thumbUrl(p.cover)} alt="" loading="lazy" /></div>
                    <strong>{p.name}</strong>
                    <span>{photos(p.count)}</span>
                  </button>
                  {p.review > 0 && (
                    <button className="review-badge" onClick={() => setReview({ kind: "place", key: p.key })}
                            aria-label={`${p.review} more photos might be from ${p.name}: review them`}>
                      {p.review.toLocaleString()} more?
                    </button>
                  )}
                </div>
              ))}
            </div>
          </section>
        )}
        {groups.length > 0 && (
          <section aria-labelledby="where-heading">
            <div className="people-head">
              <h2 id="where-heading">Where is this?</h2>
              <p className="muted">These photos seem to be from the same place. Name it once to add it to all of them.</p>
            </div>
            <div className="cover-grid" role="list">
              {shownGroups.map((g) => (
                <button key={g.photos[0].id} role="listitem" className="cover-card"
                        onClick={() => setReview({ kind: "group", group: g })}>
                  <div className="cover-img place-stack">
                    {g.photos.slice(0, 4).map((p) => <img key={p.id} src={thumbUrl(p)} alt="" loading="lazy" />)}
                  </div>
                  <strong>Name this place</strong>
                  <span>{photos(g.count)}</span>
                </button>
              ))}
            </div>
            {groups.length > GROUPS_SHOWN && (
              <div className="people-more">
                <button className="btn small" onClick={() => setAllGroups((v) => !v)}>
                  {allGroups ? "Show fewer" : `Show all ${groups.length.toLocaleString()}`}
                </button>
              </div>
            )}
          </section>
        )}
      </div>
      {dialog}
    </>
  );
}
