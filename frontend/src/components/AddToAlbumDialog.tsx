import { useEffect, useId, useState } from "react";
import { Plus } from "lucide-react";
import { albumsApi, thumbUrl, type Album } from "../api";

interface Props {
  photoIds: number[];
  onDone: (album: Album, added: number) => void;
  onClose: () => void;
}

const photos = (n: number) => `${n.toLocaleString()} ${n === 1 ? "photo" : "photos"}`;

/** Put the selected photos in an album, or in a new one. */
export default function AddToAlbumDialog({ photoIds, onDone, onClose }: Props) {
  const titleId = useId();
  const [albums, setAlbums] = useState<Album[] | null>(null);
  const [choice, setChoice] = useState<number | "new">("new");
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const n = photoIds.length;

  useEffect(() => {
    albumsApi.list().then((r) => {
      setAlbums(r.albums);
      // Most recently changed album first: usually the one being filled.
      const recent = [...r.albums].sort((a, b) => b.updated_at.localeCompare(a.updated_at))[0];
      if (recent) setChoice(recent.id);
    }, (e: Error) => setError(e.message));
  }, []);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && !busy && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [busy, onClose]);

  async function add() {
    setBusy(true);
    setError(null);
    try {
      if (choice === "new") {
        const album = await albumsApi.create(name, photoIds);
        onDone(album, album.count);
      } else {
        const r = await albumsApi.changePhotos(choice, photoIds);
        onDone(r.album, r.added);
      }
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  }

  const ready = choice !== "new" || name.trim().length > 0;

  return (
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && !busy && onClose()}>
      <div className="modal" role="dialog" aria-modal="true" aria-labelledby={titleId}>
        <h2 id={titleId}>Add {photos(n)} to an album</h2>

        {albums === null && !error && <p className="muted">Loading albums…</p>}
        {albums && (
          <div className="choice-list album-choices" role="radiogroup" aria-label="Album">
            <label className={`choice${choice === "new" ? " selected" : ""}`}>
              <input type="radio" name="album" checked={choice === "new"} onChange={() => setChoice("new")} />
              <span className="album-choice-thumb new" aria-hidden="true"><Plus size={20} /></span>
              <span>
                <strong>A new album</strong>
                {choice === "new" && (
                  <input type="text" autoFocus value={name} maxLength={120} placeholder="Album name, like “Lake house summers”"
                         aria-label="New album name" onChange={(e) => setName(e.target.value)}
                         onKeyDown={(e) => e.key === "Enter" && ready && !busy && add()} />
                )}
              </span>
            </label>
            {albums.map((a) => (
              <label key={a.id} className={`choice${choice === a.id ? " selected" : ""}`}>
                <input type="radio" name="album" checked={choice === a.id} onChange={() => setChoice(a.id)} />
                <span className="album-choice-thumb" aria-hidden="true">{a.cover && <img src={thumbUrl(a.cover)} alt="" />}</span>
                <span>
                  <strong>{a.name}</strong>
                  <span className="muted">{photos(a.count)}</span>
                </span>
              </label>
            ))}
          </div>
        )}

        {error && <p className="error">{error}</p>}
        <div className="actions end">
          <button className="btn" disabled={busy} onClick={onClose}>Cancel</button>
          <button className="btn primary" disabled={busy || !ready || albums === null} onClick={add}>
            {busy ? "Adding…" : choice === "new" ? "Make album" : "Add to album"}
          </button>
        </div>
      </div>
    </div>
  );
}
