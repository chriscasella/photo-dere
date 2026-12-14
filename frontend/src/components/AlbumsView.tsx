import { Album as AlbumIcon, Globe, Plus } from "lucide-react";
import { thumbUrl, type Album } from "../api";

interface Props {
  albums: Album[] | null;
  onOpen: (album: Album) => void;
  onNew: () => void;
  sharing?: Record<number, string>; // album id → "Shared with 6 · up to date"
}

const photos = (n: number) => `${n.toLocaleString()} ${n === 1 ? "photo" : "photos"}`;

/** Every album, as cover cards, with a card to start a new one. */
export default function AlbumsView({ albums, onOpen, onNew, sharing = {} }: Props) {
  if (albums === null) return <div className="center-fill muted">Loading albums…</div>;
  if (albums.length === 0) {
    return (
      <div className="center-fill">
        <div className="empty">
          <div className="empty-icon"><AlbumIcon size={30} aria-hidden="true" /></div>
          <h2>Make your first album</h2>
          <p className="lead">
            Albums gather photos that belong together, like “Lake house summers” or “Mom and Dad's wedding”.
            A photo can be in as many albums as you like, and you can share an album with family online.
          </p>
          <div className="actions">
            <button className="btn primary large" onClick={onNew}><Plus size={20} aria-hidden="true" /> New album</button>
          </div>
          <p className="muted small-print">Tip: select photos in Photos, then choose Add to album.</p>
        </div>
      </div>
    );
  }
  return (
    <div className="cover-grid albums-grid" role="list">
      <button role="listitem" className="cover-card new-album" onClick={onNew}>
        <div className="cover-img album"><Plus size={34} aria-hidden="true" /></div>
        <strong>New album</strong>
      </button>
      {albums.map((a) => (
        <button key={a.id} role="listitem" className="cover-card" onClick={() => onOpen(a)}>
          <div className="cover-img album">
            {a.cover ? <img src={thumbUrl(a.cover)} alt="" loading="lazy" /> : <AlbumIcon size={34} aria-hidden="true" />}
            {sharing[a.id] && <span className="album-badge" title={sharing[a.id]}><Globe size={14} aria-hidden="true" /> Online</span>}
          </div>
          <strong>{a.name}</strong>
          <span>{photos(a.count)}{sharing[a.id] ? ` · ${sharing[a.id]}` : ""}</span>
        </button>
      ))}
    </div>
  );
}
