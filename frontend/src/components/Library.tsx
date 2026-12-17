import { useCallback, useEffect, useRef, useState } from "react";
import {
  Album as AlbumIcon, ArrowLeft, CalendarDays, Download, Ellipsis, FolderPlus, Globe, ImageMinus, ImageUp, MapPin, MessageSquareText, RefreshCw,
  Search, Tag, Trash2, Undo2, UserPlus, Users, X,
} from "lucide-react";
import {
  albumsApi,
  api,
  hasFilters,
  isActive,
  NO_FILTERS,
  thumbUrl,
  safetyApi,
  shareApi,
  type Album,
  type AppStateInfo,
  type BackupStatus,
  type BulkEdit,
  type Facets,
  type Filters,
  type Job,
  type LastChange,
  type Missing,
  type PhotoDetail,
  type PhotoSummary,
  type ShareStatus,
  type SortOrder,
} from "../api";
import { pickFiles, pickFolder } from "../native";
import { parentOf } from "../paths";
import AddToAlbumDialog from "./AddToAlbumDialog";
import AlbumEditDialog from "./AlbumEditDialog";
import AlbumsView from "./AlbumsView";
import BackupDialog from "./BackupDialog";
import BulkEditDialog, { type BulkFocus } from "./BulkEditDialog";
import ExportDialog from "./ExportDialog";
import FamilyAnswers from "./FamilyAnswers";
import WebChanges from "./WebChanges";
import { useShareJob } from "./ShareSettings";
import MapView from "./MapView";
import PeopleView from "./PeopleView";
import PlacesView from "./PlacesView";
import Notifications, { describe, isQuiet, photoName, targetOf, type OpenTarget } from "./Notifications";
import PhotoGrid, { type Grouping } from "./PhotoGrid";
import RestoreDialog from "./RestoreDialog";
import ShareAlbumDialog from "./ShareAlbumDialog";
import SharedWithMe from "./SharedWithMe";
import SettingsDialog from "./SettingsDialog";
import Sidebar, { type View } from "./Sidebar";
import MenuButton from "./MenuButton";
import Viewer from "./Viewer";

interface Props {
  info: AppStateInfo;
  onInfoChange: (info: AppStateInfo) => void;
}

const SIZES = [130, 180, 240, 320];

const NEEDS: { missing: Exclude<Missing, "">; label: string; done: string }[] = [
  { missing: "date", label: "No date", done: "Every photo has a date." },
  { missing: "people", label: "No one named", done: "Everyone has been named in every photo." },
  { missing: "place", label: "No place", done: "Every photo has a place." },
  { missing: "story", label: "No story", done: "Every photo has a story." },
  { missing: "flagged", label: "Marked “needs info”", done: "No photos are marked as needing more info." },
];

/** Which photos the viewer pages through: the grid, or a list from the map. */
interface ViewerState {
  list: PhotoSummary[] | null; // null: the photos in the grid
  index: number;
  back: string;
}

const plural = (n: number) => `${n.toLocaleString()} ${n === 1 ? "photo" : "photos"}`;

export default function Library({ info }: Props) {
  const [view, setView] = useState<View>("photos");
  const [mapTab, setMapTab] = useState<"map" | "places">("map");
  const [photos, setPhotos] = useState<PhotoSummary[] | null>(null);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [facets, setFacets] = useState<Facets | null>(null);
  const [lastChange, setLastChange] = useState<LastChange | null>(null);
  const [sort, setSort] = useState<SortOrder>(() => (localStorage.getItem("sort") as SortOrder) || "date");
  const [sizeIndex, setSizeIndex] = useState(() => Number(localStorage.getItem("tileSize") ?? 1));
  const [filters, setFilters] = useState<Filters>(NO_FILTERS);
  const [search, setSearch] = useState("");
  const [viewer, setViewer] = useState<ViewerState | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [bulk, setBulk] = useState<BulkFocus | null>(null);
  const [exportOpen, setExportOpen] = useState(false);
  const [safetyOpen, setSafetyOpen] = useState(false);
  const [restoreOpen, setRestoreOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [albums, setAlbums] = useState<Album[] | null>(null);
  const [album, setAlbum] = useState<Album | null>(null); // the album open in Albums
  const [addToAlbumOpen, setAddToAlbumOpen] = useState(false);
  const [albumEdit, setAlbumEdit] = useState<{ album: Album | null } | null>(null);
  const [share, setShare] = useState<ShareStatus | null>(null);
  const [shareOpen, setShareOpen] = useState(false);
  const [answersOpen, setAnswersOpen] = useState(false);
  const [changesOpen, setChangesOpen] = useState(false);
  const [sharedWithMeOpen, setSharedWithMeOpen] = useState(false);
  const [syncJob, setSyncJob] = useState<number | null>(null);
  const autoSync = useRef(true); // stops after a failed sync (offline, say) until the next manual one
  const [settingsFocus, setSettingsFocus] = useState<"share" | undefined>(undefined);
  const checkedAnswers = useRef(false);
  const [aiVersion, setAiVersion] = useState(0);
  const aiChanged = useCallback(() => setAiVersion((v) => v + 1), []);
  const [backupStatus, setBackupStatus] = useState<BackupStatus | null>(null);
  const refreshBackup = useCallback(() => {
    safetyApi.status().then(setBackupStatus, () => undefined);
  }, []);
  useEffect(refreshBackup, [refreshBackup]);
  const [error, setError] = useState<string | null>(null);
  const [toast, setToast] = useState<string | null>(null);
  // Photos the last toast reported as deleted, so it can offer to put them back.
  const [toastDeleted, setToastDeleted] = useState<number[] | null>(null);
  // The photo the last toast was about, so it can offer to open it.
  const [toastOpen, setToastOpen] = useState<OpenTarget | null>(null);
  // Ask the viewer to show (and compare) one particular version.
  const [openVersion, setOpenVersion] = useState<{ photoId: number; versionId: number } | null>(null);
  const viewerPhotoId = useRef<number | null>(null);
  const anchor = useRef<number | null>(null);

  const trashView = view === "trash";
  const albumView = view === "albums" && album !== null;
  const gridView = view === "photos" || view === "needs" || view === "trash" || albumView;

  const reloadPhotos = useCallback(() => {
    if (!gridView) return;
    (trashView ? api.trashedPhotos() : api.photos(sort, filters)).then(
      (r) => setPhotos(r.photos),
      (e: Error) => setError(e.message),
    );
  }, [sort, filters, trashView, gridView]);

  const refreshMeta = useCallback(() => {
    api.facets().then(setFacets, () => {});
    api.lastChange().then((r) => setLastChange(r.last), () => {});
    albumsApi.list().then((r) => {
      setAlbums(r.albums);
      setAlbum((open) => (open ? r.albums.find((a) => a.id === open.id) ?? null : null));
    }, () => {});
    shareApi.status().then((s) => {
      setShare(s);
      // Only if the person asked for it in Settings (on by default once someone can edit
      // an album online): check the website once when the app opens.
      if (!checkedAnswers.current && s.connected && s.has_token && s.check_on_open) {
        checkedAnswers.current = true;
        shareApi.fetchAnswers().then((r) => { if (r.new) void shareApi.status().then(setShare); }, () => {});
        if (s.has_editors) shareApi.sync().then((r) => setSyncJob(r.job_id), () => {});
      }
      checkedAnswers.current = true;
    }, () => {});
  }, []);

  // Editors' changes on the website: brought in on request, and every 10 minutes while the app is open.
  useShareJob(syncJob, (done) => {
    setSyncJob(null);
    autoSync.current = done.status !== "failed";
    refreshMeta();
    reloadPhotos();
  });
  const syncNow = useCallback(() => {
    autoSync.current = true;
    shareApi.sync().then((r) => setSyncJob(r.job_id), (e: Error) => setError(e.message));
  }, []);
  const autoSyncOn = !!(share?.connected && share.has_token && share.has_editors && share.check_on_open);
  useEffect(() => {
    if (!autoSyncOn) return;
    const id = window.setInterval(() => {
      if (autoSync.current) shareApi.sync().then((r) => setSyncJob(r.job_id), () => {});
    }, 10 * 60 * 1000);
    return () => window.clearInterval(id);
  }, [autoSyncOn]);

  useEffect(reloadPhotos, [reloadPhotos]);
  useEffect(refreshMeta, [refreshMeta]);
  useEffect(() => localStorage.setItem("sort", sort), [sort]);
  useEffect(() => localStorage.setItem("tileSize", String(sizeIndex)), [sizeIndex]);

  // Debounce typing in the search box.
  useEffect(() => {
    const timer = window.setTimeout(() => setFilters((f) => (f.q === search ? f : { ...f, q: search })), 300);
    return () => window.clearTimeout(timer);
  }, [search]);

  // A different set of photos on screen: start selection afresh.
  useEffect(() => {
    setSelected(new Set());
    anchor.current = null;
  }, [filters, sort, view]);

  useEffect(() => {
    if (!toast) {
      setToastDeleted(null);
      setToastOpen(null);
      return;
    }
    const timer = window.setTimeout(() => setToast(null), toastDeleted || toastOpen ? 12000 : 7000);
    return () => window.clearTimeout(timer);
  }, [toast, toastDeleted, toastOpen]);

  // Poll background jobs; refresh the grid as imports add photos.
  const lastReload = useRef(0);
  const wasActive = useRef(false);
  const seenFinished = useRef<Set<number> | null>(null);
  useEffect(() => {
    let stopped = false;
    const tick = async () => {
      try {
        const { jobs } = await api.jobs();
        if (stopped) return;
        setJobs(jobs);
        const active = jobs.some(isActive);
        const now = Date.now();
        // A small import can start and finish between two polls, so also
        // refresh whenever a job finishes that we haven't seen finish yet.
        const finished = new Set(jobs.filter((j) => !isActive(j)).map((j) => j.id));
        const justDone = seenFinished.current === null ? [] : jobs.filter((j) => finished.has(j.id) && !seenFinished.current!.has(j.id));
        seenFinished.current = finished;
        // Announce what just finished, naming its photo; the viewer already reports on the photo it shows.
        const announce = justDone.filter((j) => !isQuiet(j) && !(j.photo_id && j.photo_id === viewerPhotoId.current));
        const latest = announce.sort((a, b) => b.id - a.id)[0];
        if (latest) {
          const name = photoName(latest);
          setToast(name ? `${name}: ${describe(latest).text}` : describe(latest).text);
          setToastDeleted(null);
          setToastOpen(targetOf(latest));
        }
        if ((active && now - lastReload.current > 2500) || (!active && wasActive.current) || justDone.length > 0) {
          lastReload.current = now;
          reloadPhotos();
          if (!active) {
            refreshMeta();
            refreshBackup();
          }
        }
        wasActive.current = active;
      } catch {
        /* transient; next tick retries */
      }
    };
    tick();
    const id = window.setInterval(tick, 1000);
    return () => {
      stopped = true;
      window.clearInterval(id);
    };
  }, [reloadPhotos, refreshMeta, refreshBackup]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || viewer || bulk || exportOpen || settingsOpen || safetyOpen || restoreOpen ||
          addToAlbumOpen || albumEdit || shareOpen || answersOpen || changesOpen || sharedWithMeOpen) return;
      if (selected.size > 0) clearSelection();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  function goTo(next: View, patch: Partial<Filters> = {}) {
    if (next !== view) setPhotos(null);
    setViewer(null);
    setView(next);
    if (next === "albums") {
      setAlbum(null);
      setFilters((f) => ({ ...f, album: null }));
    }
    if (next === "photos") setFilters((f) => ({ ...f, missing: "", album: null, ...patch }));
    else if (next === "needs") setFilters((f) => ({ ...f, missing: f.missing || "date", album: null, ...patch }));
  }

  /** "Shared with 3 · up to date" for each album that is online. */
  function sharingLabels(): Record<number, string> {
    const out: Record<number, string> = {};
    for (const [id, st] of Object.entries(share?.albums ?? {})) {
      const who = `Shared with ${st.people}`;
      out[Number(id)] = st.state === "changed" ? `${who} · changes not online yet`
        : st.state === "online" ? who
          : st.state === "removing" ? "Being taken down" : "Being put online";
    }
    return out;
  }

  /** Show one album's photos, with the usual grid, viewer and selection. */
  function openAlbum(a: Album) {
    setPhotos(null);
    setViewer(null);
    setView("albums");
    setAlbum(a);
    setSearch("");
    setFilters({ ...NO_FILTERS, album: a.id });
  }

  async function removeFromAlbum(ids: number[]) {
    if (!album || ids.length === 0) return;
    try {
      const r = await albumsApi.changePhotos(album.id, [], ids);
      const gone = new Set(ids);
      setPhotos((ps) => ps && ps.filter((p) => !gone.has(p.id)));
      clearSelection();
      notify(`Took ${plural(r.removed)} out of “${r.album.name}”. ${r.removed === 1 ? "It's" : "They're"} still in Photos.`);
      refreshMeta();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  async function useAsCover(id: number) {
    if (!album) return;
    try {
      await albumsApi.update(album.id, { cover_photo_id: id });
      clearSelection();
      notify(`That photo is now the cover of “${album.name}”.`);
      refreshMeta();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  async function deleteAlbum(a: Album) {
    const ok = window.confirm(
      `Delete the album “${a.name}”?\n\nThe photos in it stay in your archive; only the album goes.`,
    );
    if (!ok) return;
    try {
      await albumsApi.remove(a.id);
      goTo("albums");
      notify(`Deleted the album “${a.name}”. Its photos are still in Photos.`);
      refreshMeta();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  async function startImport(paths: string[] | null) {
    if (!paths) return;
    setError(null);
    try {
      await api.startImport(paths);
      setJobs((await api.jobs()).jobs);
    } catch (e) {
      setError((e as Error).message);
    }
  }

  const addFolder = async () => startImport(await pickFolder().then((f) => (f ? [f] : null)));
  const addFiles = async () => startImport(await pickFiles());

  function clearSelection() {
    setSelected(new Set());
    anchor.current = null;
  }

  function toggle(index: number, e: React.MouseEvent) {
    if (!photos) return;
    const next = new Set(selected);
    if (e.shiftKey && anchor.current !== null) {
      const [a, b] = [Math.min(anchor.current, index), Math.max(anchor.current, index)];
      for (let i = a; i <= b; i++) next.add(photos[i].id);
    } else {
      const id = photos[index].id;
      if (next.has(id)) next.delete(id);
      else next.add(id);
      anchor.current = index;
    }
    setSelected(next);
  }

  async function undo() {
    try {
      const r = await api.undo();
      setLastChange(r.last);
      setToast(`Undone: ${r.undone}`);
      reloadPhotos();
      refreshMeta();
      setReloadKey((k) => k + 1);
    } catch (e) {
      setError((e as Error).message);
    }
  }

  async function applyBulk(edit: Omit<BulkEdit, "ids">) {
    const ids = [...selected];
    const { changed } = await api.bulkEdit({ ids, ...edit });
    setBulk(null);
    clearSelection();
    setToast(changed ? `Updated ${plural(changed)}.` : "Nothing needed changing.");
    reloadPhotos();
    refreshMeta();
    setReloadKey((k) => k + 1);
  }

  const onSaved = useCallback(
    (d: PhotoDetail) => {
      const patch = (p: PhotoSummary) => (p.id === d.id ? { ...p, title: d.title, date: d.date_text, place: d.location } : p);
      setPhotos((ps) => ps && ps.map(patch));
      setViewer((v) => (v?.list ? { ...v, list: v.list.map(patch) } : v));
      refreshMeta();
    },
    [refreshMeta],
  );

  function notify(text: string, deleted: number[] | null = null) {
    setToast(text);
    setToastDeleted(deleted);
    setToastOpen(null);
  }

  function dismissJobs(ids: number[]) {
    const gone = new Set(ids);
    setJobs((js) => js.filter((j) => !gone.has(j.id)));
    for (const id of ids) api.dismissJob(id).catch(() => {});
  }

  /** Open the photo a notification is about, even if the current search hides it. */
  async function openPhoto(t: OpenTarget) {
    setToast(null);
    if (t.trashed) {
      goTo("trash");
      return;
    }
    const show = (list: PhotoSummary[]) => {
      const index = list.findIndex((p) => p.id === t.photoId);
      if (index < 0) {
        setError("That photo isn't in the album any more.");
        return;
      }
      setViewer({ list: null, index, back: "All photos" });
      if (t.versionId) setOpenVersion({ photoId: t.photoId, versionId: t.versionId });
    };
    if (view === "photos" && photos?.some((p) => p.id === t.photoId)) {
      show(photos);
      return;
    }
    setView("photos");
    setSearch("");
    setFilters(NO_FILTERS);
    try {
      const { photos: all } = await api.photos(sort, NO_FILTERS);
      setPhotos(all);
      show(all);
    } catch (e) {
      setError((e as Error).message);
    }
  }

  function showNewest() {
    goTo("photos");
    setSearch("");
    setFilters(NO_FILTERS);
    setSort("imported_desc");
  }

  /** Delete moves photos to Recently Deleted; nothing leaves the disk. */
  async function deletePhotos(ids: number[]) {
    if (ids.length === 0) return;
    try {
      const { count } = await api.deletePhotos(ids);
      const gone = new Set(ids);
      setPhotos((ps) => ps && ps.filter((p) => !gone.has(p.id)));
      setSelected(new Set());
      notify(`Moved ${plural(count)} to Recently Deleted.`, ids);
      refreshMeta();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  async function putBack(ids: number[]) {
    try {
      const { count } = await api.putBack(ids);
      setSelected(new Set());
      notify(`Put back ${plural(count)} in the album.`);
      reloadPhotos();
      refreshMeta();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  async function deleteForever(ids: number[]) {
    const n = plural(ids.length);
    const ok = window.confirm(
      `Delete ${n} forever?\n\nThe original ${ids.length === 1 ? "scan" : "scans"}, every edited or colorized version, ` +
        "and all the details you added will be removed from the archive. This can't be undone.\n\n" +
        "(A copy stays on your backup drive if you backed up before deleting.)",
    );
    if (!ok) return;
    try {
      const { count } = await api.deleteForever(ids);
      setSelected(new Set());
      notify(`Deleted ${plural(count)} forever.`);
      reloadPhotos();
      refreshMeta();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  const viewerList = viewer ? viewer.list ?? photos ?? [] : [];

  // Deleting from the viewer moves on to the next photo, like a slideshow.
  async function deleteFromViewer(id: number) {
    const remaining = viewerList.length - 1;
    await deletePhotos([id]);
    setViewer((v) => {
      if (!v || remaining <= 0) return null;
      const list = v.list ? v.list.filter((p) => p.id !== id) : null;
      return { ...v, list, index: Math.min(v.index, remaining - 1) };
    });
    if (viewer?.list) setReloadKey((k) => k + 1);
  }

  const closeViewer = useCallback(() => {
    setViewer(null);
    reloadPhotos(); // edits may change what matches the current filters
    setReloadKey((k) => k + 1);
  }, [reloadPhotos]);

  const clearFilters = () => {
    setSearch("");
    setFilters((f) => ({ ...NO_FILTERS, missing: f.missing }));
  };

  const count = photos?.length ?? 0;
  const total = facets?.total ?? info.archive?.photo_count ?? 0;
  const filtering = hasFilters({ ...filters, missing: "" });
  const selecting = trashView || selected.size > 0;
  const grouping: Grouping = view !== "photos" && !albumView ? "none" : sort === "date" ? "year" : "added";
  const selectedIds = () => photos?.filter((p) => selected.has(p.id)).map((p) => p.id) ?? [];

  const notifications = (
    <Notifications
      jobs={jobs}
      onCancel={(id) => api.cancelJob(id).catch(() => {})}
      onDismiss={dismissJobs}
      onOpenPhoto={(t) => void openPhoto(t)}
      onShowNewest={showNewest}
      onOpenSafety={() => setSafetyOpen(true)}
    />
  );
  const undoButton = lastChange && (
    <button className="btn ghost" onClick={undo} title={`Undo: ${lastChange.summary}`}>
      <Undo2 size={18} aria-hidden="true" /> Undo
    </button>
  );
  viewerPhotoId.current = viewer ? viewerList[viewer.index]?.id ?? null : null;

  const searchBox = (
    <div className="search">
      <Search size={19} aria-hidden="true" />
      <input
        type="search"
        value={search}
        placeholder="Search people, places, stories…"
        aria-label="Search photos"
        onChange={(e) => setSearch(e.target.value)}
      />
      {search && (
        <button className="btn small icon" aria-label="Clear search" onClick={() => setSearch("")}>
          <X size={16} aria-hidden="true" />
        </button>
      )}
    </div>
  );

  const filterSelects = (
    <>
      {facets && facets.decades.length > 0 && (
        <select aria-label="Decade" value={filters.decade ?? ""}
                onChange={(e) => setFilters((f) => ({ ...f, decade: e.target.value ? Number(e.target.value) : null }))}>
          <option value="">Any decade</option>
          {facets.decades.map((d) => <option key={d.decade} value={d.decade}>{d.decade}s ({d.count})</option>)}
        </select>
      )}
      {facets && facets.people.length > 0 && (
        <select aria-label="Person" value={filters.person ?? ""}
                onChange={(e) => setFilters((f) => ({ ...f, person: e.target.value ? Number(e.target.value) : null }))}>
          <option value="">Everyone</option>
          {facets.people.map((p) => <option key={p.id} value={p.id}>{p.name} ({p.count})</option>)}
        </select>
      )}
      {facets && facets.tags.length > 0 && (
        <select aria-label="Tag" value={filters.tag ?? ""}
                onChange={(e) => setFilters((f) => ({ ...f, tag: e.target.value ? Number(e.target.value) : null }))}>
          <option value="">Any tag</option>
          {facets.tags.map((t) => <option key={t.id} value={t.id}>{t.name} ({t.count})</option>)}
        </select>
      )}
      {filtering && <button className="btn small ghost" onClick={clearFilters}>Clear</button>}
    </>
  );

  const sizeControl = (
    <label className="size-control">
      <input type="range" min={0} max={SIZES.length - 1} step={1} value={sizeIndex}
             onChange={(e) => setSizeIndex(Number(e.target.value))} aria-label="Photo size" />
    </label>
  );

  function topbar() {
    if (selected.size > 0 && !trashView) {
      return (
        <div className="topbar">
          <div className="selection-head">
            <button className="btn icon ghost" aria-label="Clear selection" onClick={clearSelection}><X size={20} aria-hidden="true" /></button>
            <strong>{selected.size.toLocaleString()} selected</strong>
            {selected.size < count && (
              <button className="btn small" onClick={() => setSelected(new Set(photos?.map((p) => p.id)))}>
                Select all {count.toLocaleString()}
              </button>
            )}
            <span className="muted">Hold Shift to select a range.</span>
          </div>
          <span className="spacer" />
          {notifications}
        </div>
      );
    }
    const titles: Record<View, string> = {
      photos: "Photos", albums: "Albums", people: "People", years: "Years", map: "Map", needs: "Needs details", trash: "Recently deleted",
    };
    if (albumView && album) {
      return (
        <div className="topbar">
          <button className="btn ghost icon" aria-label="All albums" title="All albums" onClick={() => goTo("albums")}>
            <ArrowLeft size={20} aria-hidden="true" />
          </button>
          <h1 className="album-title">{album.name}</h1>
          <MenuButton label="Album options" className="btn ghost icon" align="left" items={[
            { label: "Rename…", onSelect: () => setAlbumEdit({ album }) },
            { label: "Delete album…", danger: true, separatorBefore: true, onSelect: () => void deleteAlbum(album) },
          ]}>
            <Ellipsis size={20} aria-hidden="true" />
          </MenuButton>
          <span className="spacer" />
          <button className={`btn${share?.albums[album.id] ? " online" : ""}`} onClick={() => setShareOpen(true)}>
            <Globe size={18} aria-hidden="true" /> {share?.albums[album.id] ? "Shared online" : "Share online…"}
          </button>
          {undoButton}
          {notifications}
        </div>
      );
    }
    return (
      <div className="topbar">
        {view === "photos" ? searchBox : <h1>{titles[view]}</h1>}
        {view === "map" && (
          <div className="segmented map-tabs" role="group" aria-label="Show">
            {(["map", "places"] as const).map((t) => (
              <button key={t} className={`btn${mapTab === t ? " active" : ""}`} aria-pressed={mapTab === t} onClick={() => setMapTab(t)}>
                {t === "map" ? "On the map" : "Places"}
              </button>
            ))}
          </div>
        )}
        <span className="spacer" />
        {view === "albums" && (
          <button className="btn" onClick={() => setSharedWithMeOpen(true)}>
            <Users size={18} aria-hidden="true" /> Shared with me
          </button>
        )}
        {view === "albums" && share?.connected && (share.has_editors || share.new_conflicts > 0) && (
          <button className="btn" onClick={() => setChangesOpen(true)}>
            {syncJob !== null ? <RefreshCw size={18} aria-hidden="true" className="spin" /> : <Globe size={18} aria-hidden="true" />}
            {" "}Changes from the website
            {share.new_conflicts > 0 && <span className="count badge">{share.new_conflicts}</span>}
          </button>
        )}
        {view === "albums" && share?.connected && (
          <button className="btn" onClick={() => setAnswersOpen(true)}>
            <MessageSquareText size={18} aria-hidden="true" /> Answers from family
            {share.new_answers > 0 && <span className="count badge">{share.new_answers}</span>}
          </button>
        )}
        {!trashView && undoButton}
        {notifications}
      </div>
    );
  }

  function grid(emptyDone?: string) {
    if (photos === null) return <div className="center-fill muted">Loading photos…</div>;
    if (photos.length === 0) {
      if (trashView) {
        return (
          <div className="center-fill">
            <div className="empty">
              <div className="empty-icon"><Trash2 size={30} aria-hidden="true" /></div>
              <h2>Nothing here</h2>
              <p className="lead">When you delete photos they wait here, so you can put them back if you change your mind.</p>
            </div>
          </div>
        );
      }
      if (filtering) {
        return (
          <div className="center-fill">
            <div className="empty">
              <h2>No photos match</h2>
              <p className="lead">Try different words, or clear the search to see everything.</p>
              <button className="btn primary large" onClick={clearFilters}>Clear search</button>
            </div>
          </div>
        );
      }
      if (albumView) {
        return (
          <div className="center-fill">
            <div className="empty">
              <div className="empty-icon"><AlbumIcon size={30} aria-hidden="true" /></div>
              <h2>This album is empty</h2>
              <p className="lead">Go to Photos, select the photos you want here, and choose Add to album.</p>
              <button className="btn primary large" onClick={() => goTo("photos")}>Go to Photos</button>
            </div>
          </div>
        );
      }
      if (emptyDone) {
        return (
          <div className="center-fill">
            <div className="empty">
              <h2>All done here</h2>
              <p className="lead">{emptyDone}</p>
            </div>
          </div>
        );
      }
      return (
        <div className="center-fill">
          <div className="empty">
            <div className="empty-icon"><FolderPlus size={30} aria-hidden="true" /></div>
            <h2>Let's add your first photos</h2>
            <p className="lead">
              Choose the folder where your scanner saves photos. Everything inside it, including folders within it,
              will be copied into your archive. Your original files stay exactly where they are.
            </p>
            <div className="actions">
              <button className="btn primary large" onClick={addFolder}>Add a folder of photos…</button>
              <button className="btn large" onClick={addFiles}>Choose individual photos…</button>
            </div>
            <p className="muted small-print">Archive location: {info.archive?.root}</p>
          </div>
        </div>
      );
    }
    return (
      <PhotoGrid
        photos={photos}
        rowHeight={SIZES[sizeIndex] ?? SIZES[1]}
        grouping={grouping}
        selecting={selecting}
        selected={selected}
        onOpen={(index) => setViewer({
          list: null, index,
          back: view === "needs" ? "Needs details" : view === "trash" ? "Recently deleted" : albumView && album ? album.name : "All photos",
        })}
        onToggle={toggle}
      />
    );
  }

  function body() {
    switch (view) {
      case "albums":
        if (!albumView) {
          return <AlbumsView albums={albums} onOpen={openAlbum} onNew={() => setAlbumEdit({ album: null })} sharing={sharingLabels()} />;
        }
        return (
          <>
            {album?.description && <p className="note album-about">{album.description}</p>}
            <div className="filterbar">
              <span className="count-text">{plural(count)}</span>
              <span className="spacer" />
              <select aria-label="Order" value={sort} onChange={(e) => setSort(e.target.value as SortOrder)}>
                <option value="date">By year taken</option>
                <option value="imported_desc">Newest added first</option>
                <option value="imported">Oldest added first</option>
              </select>
              {sizeControl}
            </div>
            {grid()}
          </>
        );
      case "people":
        return (
          <PeopleView
            facets={facets}
            onOpenPerson={(id) => goTo("photos", { person: id, decade: null, tag: null })}
            onOpenSettings={() => setSettingsOpen(true)}
            onNamed={(summary) => {
              refreshMeta();
              if (summary) {
                setToast(summary);
                setToastDeleted(null);
                setToastOpen(null);
              }
            }}
          />
        );
      case "years":
        return facets && facets.decades.length === 0 ? (
          <div className="center-fill">
            <div className="empty">
              <div className="empty-icon"><CalendarDays size={30} aria-hidden="true" /></div>
              <h2>No dates yet</h2>
              <p className="lead">Add dates to your photos, even rough ones like “summer 1962”, and they'll be grouped by decade here.</p>
              {!!facets?.missing.date && <button className="btn primary" onClick={() => goTo("needs", { missing: "date" })}>Add dates</button>}
            </div>
          </div>
        ) : (
          <div className="cover-grid" role="list">
            {facets?.decades.map((d) => (
              <button key={d.decade} role="listitem" className="cover-card" onClick={() => goTo("photos", { decade: d.decade, person: null, tag: null })}>
                <div className="cover-img decade">
                  {d.cover && <img src={thumbUrl(d.cover)} alt="" loading="lazy" />}
                  <span className="decade-label">{d.decade}s</span>
                </div>
                <span>{plural(d.count)}</span>
              </button>
            ))}
          </div>
        );
      case "map":
        if (mapTab === "places") {
          return (
            <PlacesView
              facets={facets}
              onOpenPlace={(name) => goTo("photos", { q: name, person: null, decade: null, tag: null })}
              onOpenSettings={() => setSettingsOpen(true)}
              onPlaced={(summary) => {
                refreshMeta();
                if (summary) {
                  setToast(summary);
                  setToastDeleted(null);
                  setToastOpen(null);
                }
              }}
            />
          );
        }
        return (
          <MapView
            facets={facets}
            reloadKey={reloadKey}
            onOpen={(list, index) => setViewer({ list, index, back: "Map" })}
            onAddPlaces={() => goTo("needs", { missing: "place" })}
          />
        );
      case "needs": {
        const tab = NEEDS.find((n) => n.missing === filters.missing) ?? NEEDS[0];
        return (
          <>
            <div className="tabs" role="tablist" aria-label="What's missing">
              {NEEDS.map((n) => (
                <button key={n.missing} role="tab" className="tab" aria-selected={n.missing === tab.missing}
                        onClick={() => setFilters((f) => ({ ...f, missing: n.missing }))}>
                  {n.label} <span className="count">{facets ? facets.missing[n.missing].toLocaleString() : ""}</span>
                </button>
              ))}
            </div>
            <p className="note">
              {tab.missing === "place"
                ? "Select photos taken in the same place and choose Set place, or open one to fill it in."
                : "Select several photos to fill in the same details at once, or open one to fill in its own."}
            </p>
            {grid(tab.done)}
          </>
        );
      }
      case "trash":
        return (
          <>
            <div className="filterbar">
              <div className="selection-head">
                <strong>{selected.size.toLocaleString()} selected</strong>
                <button className="btn small" disabled={count === 0} onClick={() => setSelected(new Set(photos?.map((p) => p.id)))}>
                  Select all {count.toLocaleString()}
                </button>
                {selected.size > 0 && <button className="btn small ghost" onClick={clearSelection}>Clear</button>}
              </div>
            </div>
            <p className="note">
              Photos here are hidden from the album, but nothing has been removed yet. Put them back any time, or
              delete them forever to remove their files from the archive.
            </p>
            {grid()}
          </>
        );
      default:
        return (
          <>
            <div className="filterbar">
              <span className="count-text">
                {filtering ? `${count.toLocaleString()} of ${total.toLocaleString()} photos` : plural(count)}
              </span>
              {filterSelects}
              <span className="spacer" />
              <select aria-label="Order" value={sort} onChange={(e) => setSort(e.target.value as SortOrder)}>
                <option value="date">By year taken</option>
                <option value="imported_desc">Newest added first</option>
                <option value="imported">Oldest added first</option>
              </select>
              {sizeControl}
            </div>
            {grid()}
          </>
        );
    }
  }

  const showBar = selected.size > 0;

  return (
    <div className="app">
      <Sidebar
        view={view}
        onView={(v) => goTo(v)}
        facets={facets}
        albumCount={albums?.length}
        albumBadge={(share?.new_answers ?? 0) + (share?.new_conflicts ?? 0) || undefined}
        backup={backupStatus}
        onAddFiles={addFiles}
        onAddFolder={addFolder}
        onOpenBackup={() => setSafetyOpen(true)}
        onOpenSettings={() => setSettingsOpen(true)}
      />
      <main className="main">
        {topbar()}

        {error && (
          <div className="banner error-banner">
            <span>{error}</span>
            <button className="btn small" onClick={() => setError(null)}>OK</button>
          </div>
        )}

        {body()}

        {showBar && (
          <div className="selection-bar" role="toolbar" aria-label={`${selected.size} selected photos`}>
            {trashView ? (
              <>
                <button className="btn" onClick={() => putBack([...selected])}>Put back</button>
                <button className="btn danger-text" onClick={() => deleteForever([...selected])}>Delete forever…</button>
              </>
            ) : (
              <>
                <button className="btn" onClick={() => setBulk("people")}><UserPlus size={18} aria-hidden="true" /> Add people</button>
                <button className="btn" onClick={() => setBulk("tags")}><Tag size={18} aria-hidden="true" /> Add tags</button>
                <button className="btn" onClick={() => setBulk("date")}><CalendarDays size={18} aria-hidden="true" /> Set date</button>
                <button className="btn" onClick={() => setBulk("place")}><MapPin size={18} aria-hidden="true" /> Set place</button>
                {albumView ? (
                  <>
                    {selected.size === 1 && (
                      <button className="btn" onClick={() => void useAsCover([...selected][0])}><ImageUp size={18} aria-hidden="true" /> Use as cover</button>
                    )}
                    <button className="btn" onClick={() => void removeFromAlbum([...selected])}><ImageMinus size={18} aria-hidden="true" /> Remove from album</button>
                  </>
                ) : (
                  <button className="btn" onClick={() => setAddToAlbumOpen(true)}><AlbumIcon size={18} aria-hidden="true" /> Add to album</button>
                )}
                <button className="btn" onClick={() => setExportOpen(true)}><Download size={18} aria-hidden="true" /> Export</button>
                <button className="btn danger-text" onClick={() => deletePhotos([...selected])}><Trash2 size={18} aria-hidden="true" /> Delete</button>
              </>
            )}
          </div>
        )}

        {toast && (
          <div className={`toast${showBar ? " lifted" : ""}`} role="status">
            <span>{toast}</span>
            {toastOpen && (
              <button className="btn small" onClick={() => void openPhoto(toastOpen)}>
                {toastOpen.trashed ? "Show" : toastOpen.versionId ? "Open and compare" : "Open"}
              </button>
            )}
            {toastDeleted ? (
              <button className="btn small" onClick={() => { setToast(null); void putBack(toastDeleted); }}>Put back</button>
            ) : lastChange && toast.startsWith("Updated") && (
              <button className="btn small" onClick={() => { setToast(null); void undo(); }}>Undo</button>
            )}
            <button className="btn small icon" aria-label="Dismiss" onClick={() => setToast(null)}><X size={16} aria-hidden="true" /></button>
          </div>
        )}
      </main>

      {exportOpen && (
        <ExportDialog
          photoIds={selectedIds()}
          onStarted={async () => {
            setExportOpen(false);
            setJobs((await api.jobs()).jobs);
          }}
          onClose={() => setExportOpen(false)}
        />
      )}

      {addToAlbumOpen && (
        <AddToAlbumDialog
          photoIds={selectedIds()}
          onDone={(a, added) => {
            setAddToAlbumOpen(false);
            clearSelection();
            setToast(added ? `Added ${plural(added)} to “${a.name}”.` : `Those photos were already in “${a.name}”.`);
            setToastDeleted(null);
            setToastOpen(null);
            refreshMeta();
          }}
          onClose={() => setAddToAlbumOpen(false)}
        />
      )}

      {albumEdit && (
        <AlbumEditDialog
          album={albumEdit.album}
          onDone={(a) => {
            const isNew = !albumEdit.album;
            setAlbumEdit(null);
            refreshMeta();
            if (isNew) openAlbum(a);
            else setAlbum(a);
          }}
          onClose={() => setAlbumEdit(null)}
        />
      )}

      {shareOpen && album && (
        <ShareAlbumDialog
          album={album}
          share={share}
          onChanged={refreshMeta}
          onOpenSettings={() => { setShareOpen(false); setSettingsFocus("share"); setSettingsOpen(true); }}
          onClose={() => setShareOpen(false)}
        />
      )}

      {sharedWithMeOpen && (
        <SharedWithMe
          onCopied={() => { refreshMeta(); reloadPhotos(); }}
          onOpenAlbum={(id) => {
            setSharedWithMeOpen(false);
            void albumsApi.list().then((r) => {
              setAlbums(r.albums);
              const found = r.albums.find((a) => a.id === id);
              if (found) openAlbum(found);
            });
          }}
          onClose={() => setSharedWithMeOpen(false)}
        />
      )}
      {changesOpen && (
        <WebChanges
          canSync={!!share?.has_token}
          syncing={syncJob !== null}
          onSync={syncNow}
          onChanged={() => { refreshMeta(); reloadPhotos(); }}
          onPublishing={() => refreshMeta()}
          onOpenPhoto={(photoId) => { setChangesOpen(false); void openPhoto({ photoId }); }}
          onClose={() => setChangesOpen(false)}
        />
      )}

      {answersOpen && (
        <FamilyAnswers
          canFetch={!!share?.has_token}
          onChanged={() => { refreshMeta(); reloadPhotos(); }}
          onOpenPhoto={(photoId) => { setAnswersOpen(false); void openPhoto({ photoId }); }}
          onClose={() => setAnswersOpen(false)}
        />
      )}

      {safetyOpen && (
        <BackupDialog
          onClose={() => setSafetyOpen(false)}
          onChanged={refreshBackup}
          onRestore={() => { setSafetyOpen(false); setRestoreOpen(true); }}
        />
      )}

      {restoreOpen && (
        <RestoreDialog
          suggestedParent={parentOf(info.archive?.root ?? info.default_archive_root)}
          onDone={() => window.location.reload()}
          onClose={() => setRestoreOpen(false)}
        />
      )}

      {bulk && (
        <BulkEditDialog count={selected.size} facets={facets} focus={bulk} onApply={applyBulk} onClose={() => setBulk(null)} />
      )}

      {viewer && viewerList[viewer.index] && (
        <Viewer
          photos={viewerList}
          index={viewer.index}
          backLabel={viewer.back}
          facets={facets}
          reloadKey={reloadKey}
          lastChange={lastChange}
          onIndexChange={(index) => setViewer((v) => (v ? { ...v, index } : v))}
          onClose={closeViewer}
          onSaved={onSaved}
          onUndo={undo}
          onVersionsChanged={reloadPhotos}
          onDelete={deleteFromViewer}
          onOpenSettings={() => setSettingsOpen(true)}
          aiVersion={aiVersion}
          openVersion={openVersion}
        />
      )}

      {settingsOpen && (
        <SettingsDialog
          focus={settingsFocus}
          onClose={() => { setSettingsOpen(false); setSettingsFocus(undefined); }}
          onChanged={aiChanged}
          onShareChanged={refreshMeta}
        />
      )}
    </div>
  );
}
