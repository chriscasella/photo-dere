import { useEffect, useId, useState } from "react";
import { albumsApi, type Album } from "../api";

interface Props {
  album: Album | null; // null: a new album
  onDone: (album: Album) => void;
  onClose: () => void;
}

/** Name (and describe) a new album, or rename one. */
export default function AlbumEditDialog({ album, onDone, onClose }: Props) {
  const titleId = useId();
  const [name, setName] = useState(album?.name ?? "");
  const [description, setDescription] = useState(album?.description ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && !busy && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [busy, onClose]);

  async function save() {
    setBusy(true);
    setError(null);
    try {
      onDone(album ? await albumsApi.update(album.id, { name, description }) : await albumsApi.create(name, [], description));
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  }

  return (
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && !busy && onClose()}>
      <div className="modal" role="dialog" aria-modal="true" aria-labelledby={titleId}>
        <h2 id={titleId}>{album ? "Rename album" : "New album"}</h2>
        <label className="field" htmlFor={`${titleId}-name`}>Name</label>
        <input id={`${titleId}-name`} type="text" autoFocus value={name} maxLength={120}
               placeholder="Like “Lake house summers”" onChange={(e) => setName(e.target.value)}
               onKeyDown={(e) => e.key === "Enter" && name.trim() && !busy && save()} />
        <label className="field" htmlFor={`${titleId}-about`}>About this album <span className="muted">(optional)</span></label>
        <textarea id={`${titleId}-about`} rows={3} value={description}
                  placeholder="A few words shown at the top of the album, for you and for family."
                  onChange={(e) => setDescription(e.target.value)} />
        {error && <p className="error">{error}</p>}
        <div className="actions end">
          <button className="btn" disabled={busy} onClick={onClose}>Cancel</button>
          <button className="btn primary" disabled={busy || !name.trim()} onClick={save}>
            {busy ? "Saving…" : album ? "Save" : "Make album"}
          </button>
        </div>
      </div>
    </div>
  );
}
