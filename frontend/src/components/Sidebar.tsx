import { useEffect, useRef, useState } from "react";
import {
  Album as AlbumIcon, ChevronDown, CircleAlert, FilePlus2, FolderPlus, Images, Map as MapIcon, Plus, Settings, Trash2, Users, CalendarDays,
} from "lucide-react";
import { BACKUP_REMINDER_DAYS, daysAgo, type BackupStatus, type Facets } from "../api";

export type View = "photos" | "albums" | "people" | "years" | "map" | "needs" | "trash";

interface Props {
  view: View;
  onView: (view: View) => void;
  facets: Facets | null;
  albumCount?: number;
  albumBadge?: number; // new answers from family, and website changes that need a choice
  backup: BackupStatus | null;
  onAddFiles: () => void;
  onAddFolder: () => void;
  onOpenBackup: () => void;
  onOpenSettings: () => void;
}

const NAV: { view: View; label: string; Icon: typeof Images }[] = [
  { view: "photos", label: "Photos", Icon: Images },
  { view: "albums", label: "Albums", Icon: AlbumIcon },
  { view: "people", label: "People", Icon: Users },
  { view: "years", label: "Years", Icon: CalendarDays },
  { view: "map", label: "Map", Icon: MapIcon },
  { view: "needs", label: "Needs details", Icon: CircleAlert },
];

export default function Sidebar({ view, onView, facets, albumCount, albumBadge, backup, onAddFiles, onAddFolder, onOpenBackup, onOpenSettings }: Props) {
  const [addOpen, setAddOpen] = useState(false);
  const menuRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!addOpen) return;
    const onDown = (e: MouseEvent) => menuRef.current && !menuRef.current.contains(e.target as Node) && setAddOpen(false);
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.stopImmediatePropagation();
        setAddOpen(false);
      }
    };
    window.addEventListener("mousedown", onDown);
    window.addEventListener("keydown", onKey, true);
    return () => {
      window.removeEventListener("mousedown", onDown);
      window.removeEventListener("keydown", onKey, true);
    };
  }, [addOpen]);

  const counts: Partial<Record<View, number | undefined>> = facets
    ? {
        photos: facets.total,
        albums: albumCount,
        people: facets.people.length,
        map: facets.total - facets.missing.place,
        needs: facets.missing.date,
        trash: facets.trashed,
      }
    : {};

  const overdue = !!backup && backup.photos > 0 &&
    (backup.days_since === null || backup.days_since >= BACKUP_REMINDER_DAYS);

  return (
    <nav className="sidebar" aria-label="Library">
      <div className="brand">
        <span className="brand-mark" aria-hidden="true"><Images size={18} /></span>
        Family Photos
      </div>

      <div className="add-menu" ref={menuRef}>
        <button className="btn primary" aria-haspopup="menu" aria-expanded={addOpen} onClick={() => setAddOpen((o) => !o)}>
          <Plus size={18} aria-hidden="true" /> Add photos <ChevronDown size={16} aria-hidden="true" />
        </button>
        {addOpen && (
          <div className="menu" role="menu">
            <button role="menuitem" onClick={() => { setAddOpen(false); onAddFolder(); }}>
              <FolderPlus size={18} aria-hidden="true" /> A folder of photos…
            </button>
            <button role="menuitem" onClick={() => { setAddOpen(false); onAddFiles(); }}>
              <FilePlus2 size={18} aria-hidden="true" /> Individual photos…
            </button>
          </div>
        )}
      </div>

      {NAV.map(({ view: v, label, Icon }) => (
        <button key={v} className="nav-item" aria-current={view === v ? "page" : undefined} onClick={() => onView(v)}>
          <Icon size={20} aria-hidden="true" /> {label}
          {v === "albums" && !!albumBadge ? (
            <span className="count badge" title={`${albumBadge} from family to look at`}>{albumBadge}</span>
          ) : counts[v] !== undefined && counts[v]! > 0 && <span className="count">{counts[v]!.toLocaleString()}</span>}
        </button>
      ))}
      <div className="nav-sep" />
      <button className="nav-item" aria-current={view === "trash" ? "page" : undefined} onClick={() => onView("trash")}>
        <Trash2 size={20} aria-hidden="true" /> Recently deleted
        {!!counts.trash && <span className="count">{counts.trash.toLocaleString()}</span>}
      </button>

      {backup && backup.photos > 0 && (
        <div className="backup-card">
          <strong>
            <span className={`dot${overdue ? " warn" : ""}`} aria-hidden="true" />
            {backup.days_since === null ? "Not backed up yet" : `Backed up ${daysAgo(backup.days_since)}`}
          </strong>
          {backup.days_since === null && (
            <span className="muted">
              {backup.photos.toLocaleString()} {backup.photos === 1 ? "photo only exists" : "photos only exist"} on this computer.
            </span>
          )}
          <button className="btn link" onClick={onOpenBackup}>{overdue ? "Back up now" : "Backup & safety"}</button>
        </div>
      )}
      {(!backup || backup.photos === 0) && <div style={{ marginTop: "auto" }} />}
      <button className="nav-item settings" onClick={onOpenSettings}>
        <Settings size={20} aria-hidden="true" /> Settings
      </button>
    </nav>
  );
}
