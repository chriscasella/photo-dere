import { useCallback, useEffect, useState } from "react";
import { ScanFace, Users } from "lucide-react";
import { faceUrl, facesApi, thumbUrl, type FaceGroup, type Facets, type FacesOverview } from "../api";
import FaceReview, { type ReviewTarget } from "./FaceReview";

interface Props {
  facets: Facets | null;
  onOpenPerson: (personId: number) => void;
  onOpenSettings: () => void;
  onNamed: (summary: string) => void; // names changed: refresh people and photos
}

const GROUPS_SHOWN = 12;
const photos = (n: number) => `${n.toLocaleString()} ${n === 1 ? "photo" : "photos"}`;

/** Everyone named, the faces waiting to be confirmed for them, and the
 *  look-alike faces no one has named yet. */
export default function PeopleView({ facets, onOpenPerson, onOpenSettings, onNamed }: Props) {
  const [overview, setOverview] = useState<FacesOverview | null>(null);
  const [groups, setGroups] = useState<FaceGroup[]>([]);
  const [review, setReview] = useState<ReviewTarget | null>(null);
  const [allGroups, setAllGroups] = useState(false);

  const load = useCallback(() => {
    facesApi.overview().then((o) => {
      setOverview(o);
      if (o.installed) facesApi.groups().then((r) => setGroups(r.groups), () => undefined);
    }, () => undefined);
  }, []);

  // Reload when names change (facets) and, while faces are being found, every few seconds.
  useEffect(load, [load, facets]);
  useEffect(() => {
    if (!overview?.scanning) return;
    const id = window.setInterval(load, 4000);
    return () => window.clearInterval(id);
  }, [overview?.scanning, load]);

  const people = facets?.people ?? [];
  const shownGroups = allGroups ? groups : groups.slice(0, GROUPS_SHOWN);

  let banner = null;
  if (overview && !overview.installed && overview.photos > 0) {
    banner = (
      <div className="faces-banner">
        <ScanFace size={22} aria-hidden="true" />
        <div>
          <strong>Find people automatically</strong>
          <p>
            Add the Faces pack and the app will find the faces in your photos and spot the same person in
            other photos, so you only have to name each person once.
          </p>
        </div>
        <button className="btn" onClick={onOpenSettings}>Set up…</button>
      </div>
    );
  } else if (overview?.scanning) {
    const pct = overview.photos ? Math.round((overview.scanned / overview.photos) * 100) : 0;
    banner = (
      <div className="faces-banner" aria-live="polite">
        <ScanFace size={22} aria-hidden="true" />
        <div>
          <strong>Looking for faces</strong>
          <p>
            {overview.scanned.toLocaleString()} of {photos(overview.photos)} looked at. People will be suggested as faces
            are found. You can keep using the app meanwhile.
          </p>
        </div>
        <div className="progress" role="progressbar" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}
             aria-label="Looking for faces">
          <div className="progress-fill" style={{ width: `${pct}%` }} />
        </div>
      </div>
    );
  } else if (overview?.installed && overview.scanned < overview.photos) {
    banner = (
      <div className="faces-banner">
        <ScanFace size={22} aria-hidden="true" />
        <div>
          <strong>{photos(overview.photos - overview.scanned)} not looked at for faces yet</strong>
          <p>Looking for faces was stopped before it finished.</p>
        </div>
        <button className="btn" onClick={() => facesApi.scan().then(load, () => undefined)}>Look for faces</button>
      </div>
    );
  }

  const dialog = review && (
    <FaceReview
      target={review}
      names={people.map((p) => p.name)}
      onClose={() => setReview(null)}
      onNamed={(summary) => {
        setReview(null);
        onNamed(summary);
        load();
      }}
    />
  );

  if (people.length === 0 && groups.length === 0) {
    return (
      <>
        {banner}
        <div className="center-fill">
          <div className="empty">
            <div className="empty-icon"><Users size={30} aria-hidden="true" /></div>
            <h2>No one named yet</h2>
            <p className="lead">
              {overview?.installed
                ? overview.scanning
                  ? "Faces that turn up in several photos will appear here, ready to be named."
                  : "Open a photo and name the people in it. Everyone you name gets a page here."
                : "Open a photo and add the people in it. Everyone you name gets a page here."}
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
        {people.length > 0 && (
          <section aria-labelledby="people-heading">
            {groups.length > 0 && <div className="people-head"><h2 id="people-heading">Named</h2></div>}
            <div className="cover-grid" role="list" aria-label={groups.length > 0 ? undefined : "People"}>
              {people.map((p) => {
                const toReview = overview?.review[String(p.id)] ?? 0;
                return (
                  <div key={p.id} role="listitem" className="person-card">
                    <button className="cover-card round" onClick={() => onOpenPerson(p.id)}>
                      <div className="cover-img">
                        {p.face ? <img src={faceUrl(p.face)} alt="" loading="lazy" />
                          : p.cover ? <img src={thumbUrl(p.cover)} alt="" loading="lazy" />
                            : <Users size={36} aria-hidden="true" />}
                      </div>
                      <strong>{p.name}</strong>
                      <span>{photos(p.count)}</span>
                    </button>
                    {toReview > 0 && (
                      <button className="review-badge" onClick={() => setReview({ kind: "person", personId: p.id })}
                              aria-label={`${toReview} more photos might be ${p.name}: review them`}>
                        {toReview.toLocaleString()} more?
                      </button>
                    )}
                  </div>
                );
              })}
            </div>
          </section>
        )}
        {groups.length > 0 && (
          <section aria-labelledby="who-heading">
            <div className="people-head">
              <h2 id="who-heading">Who is this?</h2>
              <p className="muted">These faces turn up in several photos. Name each one once to tag all of their photos.</p>
            </div>
            <div className="cover-grid" role="list">
              {shownGroups.map((g) => (
                <button key={g.cover} role="listitem" className="cover-card round"
                        onClick={() => setReview({ kind: "group", group: g })}>
                  <div className="cover-img"><img src={faceUrl(g.cover)} alt="" loading="lazy" /></div>
                  <strong>Name this person</strong>
                  <span>In {photos(g.count)}</span>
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
