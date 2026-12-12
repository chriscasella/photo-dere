import { useCallback, useEffect, useId, useState } from "react";
import { Check, X } from "lucide-react";
import { faceUrl, facesApi, type PhotoFace } from "../api";

interface Props {
  photoId: number;
  people: string[];   // the photo's people: when they change, faces may have been un-named
  names: string[];    // everyone named in the archive, offered while typing
  onPeopleChanged: () => void;
}

/** The faces found in a photo: who each one is, or a guess to confirm. */
export default function FacesStrip({ photoId, people, names, onPeopleChanged }: Props) {
  const [faces, setFaces] = useState<PhotoFace[] | null>(null);
  const [naming, setNaming] = useState<number | null>(null);
  const [typed, setTyped] = useState("");
  const [error, setError] = useState<string | null>(null);
  const listId = useId();
  const peopleKey = people.join("\n");

  const load = useCallback(() => {
    facesApi.ofPhoto(photoId).then((r) => setFaces(r.faces), () => setFaces([]));
  }, [photoId]);

  useEffect(() => {
    setNaming(null);
    setError(null);
  }, [photoId]);
  useEffect(load, [load, peopleKey]);

  const visible = faces?.filter((f) => !f.ignored) ?? [];
  if (visible.length === 0) return null;

  const act = async (work: Promise<unknown>, peopleChange = true) => {
    setError(null);
    try {
      await work;
      setNaming(null);
      setTyped("");
      if (peopleChange) onPeopleChanged();
      load();
    } catch (e) {
      setError((e as Error).message);
    }
  };

  return (
    <div className="faces-strip">
      <ul className="face-list" aria-label="Faces in this photo">
        {visible.map((f) => (
          <li key={f.id} className={`face-item${f.person ? " named" : ""}`}>
            <img src={faceUrl(f.id)} alt="" className="face-chip" />
            {f.person ? (
              <span className="face-name">
                <span>{f.person.name}</span>
                <button className="face-x" title={`This isn't ${f.person.name}`} aria-label={`This face isn't ${f.person.name}`}
                        onClick={() => void act(facesApi.unname(f.id))}>
                  <X size={14} aria-hidden="true" />
                </button>
              </span>
            ) : naming === f.id ? (
              <form className="face-form" onSubmit={(e) => {
                e.preventDefault();
                if (typed.trim()) void act(facesApi.name([f.id], typed.trim()));
              }}>
                <input autoFocus list={listId} value={typed} placeholder="Name" aria-label="Who is this?"
                       onChange={(e) => setTyped(e.target.value)}
                       onKeyDown={(e) => e.key === "Escape" && setNaming(null)} />
                <button type="button" className="btn link" onClick={() => void act(facesApi.ignore(f.id), false)}>
                  Don't ask about this face
                </button>
              </form>
            ) : f.suggestion ? (
              <span className="face-guess">
                <span className={f.suggestion.likely ? "" : "muted"}>{f.suggestion.name}?</span>
                <span className="face-guess-actions">
                  <button className="face-yes" aria-label={`Yes, this is ${f.suggestion.name}`} title={`Yes, it's ${f.suggestion.name}`}
                          onClick={() => void act(facesApi.name([f.id], f.suggestion!.name))}>
                    <Check size={14} strokeWidth={3} aria-hidden="true" />
                  </button>
                  <button className="face-x" aria-label={`No, this isn't ${f.suggestion.name}`} title={`No, it isn't ${f.suggestion.name}`}
                          onClick={() => void act(facesApi.reject(f.id, f.suggestion!.id), false)}>
                    <X size={14} aria-hidden="true" />
                  </button>
                </span>
              </span>
            ) : (
              <button className="btn link face-who" onClick={() => { setNaming(f.id); setTyped(""); }}>Who is this?</button>
            )}
          </li>
        ))}
      </ul>
      <datalist id={listId}>{names.map((n) => <option key={n} value={n} />)}</datalist>
      {error && <p className="error">{error}</p>}
    </div>
  );
}
