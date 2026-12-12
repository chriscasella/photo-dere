import { useCallback, useEffect, useRef, useState } from "react";
import {
  api,
  hasFilters,
  isActive,
  NO_FILTERS,
  type AppStateInfo,
  type BulkEdit,
  type Facets,
  type Filters,
  type Job,
  type LastChange,
  type Missing,
  type PhotoDetail,
  type PhotoSummary,
  type SortOrder,
} from "../api";
import { pickFiles, pickFolder } from "../native";
import BackupDialog from "./BackupDialog";
import BulkEditDialog from "./BulkEditDialog";
import ExportDialog from "./ExportDialog";
import RestoreDialog from "./RestoreDialog";
import SettingsDialog from "./SettingsDialog";
import { BACKUP_REMINDER_DAYS, daysAgo, safetyApi, type BackupStatus } from "../api";
import { parentOf } from "../paths";
import Notifications, { describe, isQuiet, photoName, targetOf, type OpenTarget } from "./Notifications";
import PhotoGrid from "./PhotoGrid";
import Viewer from "./Viewer";

interface Props {
  info: AppStateInfo;
  onInfoChange: (info: AppStateInfo) => void;
}

const SIZES = [140, 200, 280, 380];

export default function Library({ info }: Props) {
  const [photos, setPhotos] = useState<PhotoSummary[] | null>(null);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [facets, setFacets] = useState<Facets | null>(null);
  const [lastChange, setLastChange] = useState<LastChange | null>(null);
  const [sort, setSort] = useState<SortOrder>(() => (localStorage.getItem("sort") as SortOrder) || "imported");
  const [sizeIndex, setSizeIndex] = useState(() => Number(localStorage.getItem("tileSize") ?? 1));
  const [filters, setFilters] = useState<Filters>(NO_FILTERS);
  const [search, setSearch] = useState("");
  const [viewerIndex, setViewerIndex] = useState<number | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [selectMode, setSelectMode] = useState(false);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [bulkOpen, setBulkOpen] = useState(false);
  const [exportOpen, setExportOpen] = useState(false);
  const [safetyOpen, setSafetyOpen] = useState(false);
  const [restoreOpen, setRestoreOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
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
  const [trashView, setTrashView] = useState(false);
  const anchor = useRef<number | null>(null);

  const reloadPhotos = useCallback(() => {
    (trashView ? api.trashedPhotos() : api.photos(sort, filters)).then(
      (r) => setPhotos(r.photos),
      (e: Error) => setError(e.message),
    );
  }, [sort, filters, trashView]);

  const refreshMeta = useCallback(() => {
    api.facets().then(setFacets, () => {});
    api.lastChange().then((r) => setLastChange(r.last), () => {});
  }, []);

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
  }, [filters, sort, trashView]);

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
        const newlyFinished = justDone.length > 0;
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
        if ((active && now - lastReload.current > 2500) || (!active && wasActive.current) || newlyFinished) {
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
      if (e.key !== "Escape" || viewerIndex !== null || bulkOpen || exportOpen || settingsOpen) return;
      if (trashView) openTrash(false);
      else if (selectMode) exitSelect();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [selectMode, viewerIndex, bulkOpen, exportOpen, trashView, settingsOpen]);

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

  function exitSelect() {
    setSelectMode(false);
    setSelected(new Set());
    anchor.current = null;
  }

  function onTileClick(index: number, e: React.MouseEvent) {
    if (!photos) return;
    if (!selectMode) {
      setViewerIndex(index);
      return;
    }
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
    setBulkOpen(false);
    exitSelect();
    setToast(changed ? `Updated ${changed.toLocaleString()} ${changed === 1 ? "photo" : "photos"}.` : "Nothing needed changing.");
    reloadPhotos();
    refreshMeta();
  }

  const onSaved = useCallback(
    (d: PhotoDetail) => {
      setPhotos((ps) => ps && ps.map((p) => (p.id === d.id ? { ...p, title: d.title, date: d.date_text } : p)));
      refreshMeta();
    },
    [refreshMeta],
  );

  const plural = (n: number) => `${n.toLocaleString()} ${n === 1 ? "photo" : "photos"}`;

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
      openTrash(true);
      return;
    }
    const show = (list: PhotoSummary[]) => {
      const index = list.findIndex((p) => p.id === t.photoId);
      if (index < 0) {
        setError("That photo isn't in the album any more.");
        return;
      }
      setViewerIndex(index);
      if (t.versionId) setOpenVersion({ photoId: t.photoId, versionId: t.versionId });
    };
    if (!trashView && photos?.some((p) => p.id === t.photoId)) {
      show(photos);
      return;
    }
    setTrashView(false);
    setSelectMode(false);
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
    openTrash(false);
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

  function openTrash(open: boolean) {
    setPhotos(null);
    setViewerIndex(null);
    setTrashView(open);
    setSelectMode(open);
    setSelected(new Set());
  }

  // Deleting from the viewer moves on to the next photo, like a slideshow.
  async function deleteFromViewer(id: number) {
    const remaining = (photos?.length ?? 1) - 1;
    await deletePhotos([id]);
    setViewerIndex((i) => (i === null || remaining <= 0 ? null : Math.min(i, remaining - 1)));
  }

  const closeViewer = useCallback(() => {
    setViewerIndex(null);
    reloadPhotos(); // edits may change what matches the current filters
  }, [reloadPhotos]);

  const clearFilters = () => {
    setSearch("");
    setFilters(NO_FILTERS);
  };

  const count = photos?.length ?? 0;
  const backupOverdue = !!backupStatus && backupStatus.photos > 0 &&
    (backupStatus.days_since === null || backupStatus.days_since >= BACKUP_REMINDER_DAYS);
  const total = facets?.total ?? info.archive?.photo_count ?? 0;
  const filtering = hasFilters(filters);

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
  viewerPhotoId.current = viewerIndex !== null ? photos?.[viewerIndex]?.id ?? null : null;

  return (
    <div className="library">
      <header className="toolbar">
        <div className="toolbar-title">
          <h1>{trashView ? "Recently Deleted" : "Family Photo Archive"}</h1>
        </div>
        {trashView ? (
          <div className="toolbar-controls">
            {notifications}
            <button className="btn primary" onClick={() => openTrash(false)}>← Back to All Photos</button>
          </div>
        ) : (
        <div className="toolbar-controls">
          {lastChange && (
            <button className="btn undo" onClick={undo} title="Undo the most recent change to photo details">
              ↶ Undo: {lastChange.summary}
            </button>
          )}
          {backupStatus && (
            <button
              className={`btn backup-chip${backupOverdue ? " overdue" : ""}`}
              onClick={() => setSafetyOpen(true)}
              title="Back up your archive, check it for damage, or restore it"
            >
              {backupStatus.days_since === null
                ? backupStatus.photos > 0 ? "⚠ Not Backed Up" : "Backup"
                : `${backupOverdue ? "⚠ " : "✓ "}Backed Up ${daysAgo(backupStatus.days_since)}`}
            </button>
          )}
          <button className={`btn${selectMode ? " active" : ""}`} onClick={() => (selectMode ? exitSelect() : setSelectMode(true))}>
            {selectMode ? "Done Selecting" : "Select Photos"}
          </button>
          {notifications}
          <button className="btn" onClick={() => setSettingsOpen(true)} title="Settings, including the AI photo tools">
            ⚙ Settings
          </button>
          <button className="btn" onClick={addFiles}>Add Photos…</button>
          <button className="btn primary" onClick={addFolder}>Add a Folder…</button>
        </div>
        )}
      </header>

      {trashView ? (
        <div className="filterbar trash-note">
          Photos here are hidden from the album, but nothing has been removed yet. Put them back any
          time, or delete them forever to remove their files from the archive.
        </div>
      ) : (
      <div className="filterbar">
        <input
          type="search"
          className="search"
          value={search}
          placeholder="Search titles, stories, people, places…"
          aria-label="Search photos"
          onChange={(e) => setSearch(e.target.value)}
        />
        {facets && facets.people.length > 0 && (
          <select
            aria-label="Person"
            value={filters.person ?? ""}
            onChange={(e) => setFilters((f) => ({ ...f, person: e.target.value ? Number(e.target.value) : null }))}
          >
            <option value="">Everyone</option>
            {facets.people.map((p) => (
              <option key={p.id} value={p.id}>{p.name} ({p.count})</option>
            ))}
          </select>
        )}
        {facets && facets.decades.length > 0 && (
          <select
            aria-label="Decade"
            value={filters.decade ?? ""}
            onChange={(e) => setFilters((f) => ({ ...f, decade: e.target.value ? Number(e.target.value) : null }))}
          >
            <option value="">Any decade</option>
            {facets.decades.map((d) => (
              <option key={d.decade} value={d.decade}>{d.decade}s ({d.count})</option>
            ))}
          </select>
        )}
        {facets && facets.tags.length > 0 && (
          <select
            aria-label="Tag"
            value={filters.tag ?? ""}
            onChange={(e) => setFilters((f) => ({ ...f, tag: e.target.value ? Number(e.target.value) : null }))}
          >
            <option value="">Any tag</option>
            {facets.tags.map((t) => (
              <option key={t.id} value={t.id}>{t.name} ({t.count})</option>
            ))}
          </select>
        )}
        <select
          aria-label="Show"
          value={filters.missing}
          onChange={(e) => setFilters((f) => ({ ...f, missing: e.target.value as Missing }))}
        >
          <option value="">All photos</option>
          <option value="date">Missing a date{facets ? ` (${facets.missing.date})` : ""}</option>
          <option value="people">No one named yet{facets ? ` (${facets.missing.people})` : ""}</option>
          <option value="story">No story yet{facets ? ` (${facets.missing.story})` : ""}</option>
          <option value="flagged">Marked “needs info”{facets ? ` (${facets.missing.flagged})` : ""}</option>
        </select>
        {filtering && <button className="btn small" onClick={clearFilters}>Clear Search</button>}
      </div>
      )}

      <div className="countbar">
        {trashView ? (
          <>
            <strong>{selected.size.toLocaleString()} selected</strong>
            <button className="btn small" disabled={count === 0} onClick={() => setSelected(new Set(photos?.map((p) => p.id)))}>
              Select All {count.toLocaleString()}
            </button>
            {selected.size > 0 && <button className="btn small" onClick={() => setSelected(new Set())}>Clear</button>}
            <span className="filler" />
            <button className="btn" disabled={selected.size === 0} onClick={() => putBack([...selected])}>
              Put Back
            </button>
            <button className="btn danger" disabled={selected.size === 0} onClick={() => deleteForever([...selected])}>
              Delete Forever…
            </button>
          </>
        ) : selectMode ? (
          <>
            <strong>{selected.size.toLocaleString()} selected</strong>
            <span className="muted">Click photos to select them. Hold Shift to select a range.</span>
            <button className="btn small" onClick={() => setSelected(new Set(photos?.map((p) => p.id)))}>
              Select All {count.toLocaleString()}
            </button>
            {selected.size > 0 && <button className="btn small" onClick={() => setSelected(new Set())}>Clear</button>}
            <span className="filler" />
            <button className="btn" disabled={selected.size === 0} onClick={() => deletePhotos([...selected])}>
              Delete
            </button>
            <button className="btn" disabled={selected.size === 0} onClick={() => setExportOpen(true)}>
              Export Selected…
            </button>
            <button className="btn primary" disabled={selected.size === 0} onClick={() => setBulkOpen(true)}>
              Edit Selected…
            </button>
          </>
        ) : (
          <span className="muted">
            {filtering
              ? `Showing ${count.toLocaleString()} of ${total.toLocaleString()} photos`
              : `${count.toLocaleString()} ${count === 1 ? "photo" : "photos"}`}
          </span>
        )}
        {!selectMode && (
          <>
            <span className="filler" />
            {!!facets?.trashed && (
              <button className="btn small" onClick={() => openTrash(true)}>
                Recently Deleted ({facets.trashed.toLocaleString()})
              </button>
            )}
            <label className="inline-field">
              Order
              <select value={sort} onChange={(e) => setSort(e.target.value as SortOrder)}>
                <option value="imported">Oldest added first</option>
                <option value="imported_desc">Newest added first</option>
                <option value="date">By date taken</option>
              </select>
            </label>
            <label className="inline-field">
              Size
              <input
                type="range"
                min={0}
                max={SIZES.length - 1}
                step={1}
                value={sizeIndex}
                onChange={(e) => setSizeIndex(Number(e.target.value))}
                aria-label="Photo size"
              />
            </label>
          </>
        )}
      </div>

      {error && (
        <div className="banner error-banner">
          <span>{error}</span>
          <button className="btn small" onClick={() => setError(null)}>OK</button>
        </div>
      )}

      {photos === null ? (
        <div className="center-fill muted">Loading photos…</div>
      ) : photos.length === 0 && trashView ? (
        <div className="center-fill">
          <div className="empty">
            <h2>Nothing here</h2>
            <p className="lead">
              When you delete photos they wait here, so you can put them back if you change your mind.
            </p>
            <button className="btn primary large" onClick={() => openTrash(false)}>Back to All Photos</button>
          </div>
        </div>
      ) : photos.length === 0 && filtering ? (
        <div className="center-fill">
          <div className="empty">
            <h2>No photos match</h2>
            <p className="lead">Try different words, or clear the search to see everything.</p>
            <button className="btn primary large" onClick={clearFilters}>Clear Search</button>
          </div>
        </div>
      ) : photos.length === 0 ? (
        <div className="center-fill">
          <div className="empty">
            <h2>Let's add your first photos</h2>
            <p className="lead">
              Choose the folder where your scanner saves photos. Everything inside it — including
              folders within it — will be copied into your archive. Your original files stay exactly
              where they are.
            </p>
            <div className="actions">
              <button className="btn primary large" onClick={addFolder}>Add a Folder of Photos…</button>
              <button className="btn large" onClick={addFiles}>Choose Individual Photos…</button>
            </div>
            <p className="muted small-print">Archive location: {info.archive?.root}</p>
          </div>
        </div>
      ) : (
        <PhotoGrid
          photos={photos}
          tileSize={SIZES[sizeIndex] ?? SIZES[1]}
          selectMode={selectMode}
          selected={selected}
          onTileClick={onTileClick}
        />
      )}

      {toast && (
        <div className="toast" role="status">
          <span>{toast}</span>
          {toastOpen && (
            <button className="btn small" onClick={() => void openPhoto(toastOpen)}>
              {toastOpen.trashed ? "Show" : toastOpen.versionId ? "Open and Compare" : "Open"}
            </button>
          )}
          {toastDeleted ? (
            <button className="btn small" onClick={() => { setToast(null); void putBack(toastDeleted); }}>Put Back</button>
          ) : lastChange && toast.startsWith("Updated") && (
            <button className="btn small" onClick={() => { setToast(null); void undo(); }}>Undo</button>
          )}
          <button className="btn small" onClick={() => setToast(null)}>OK</button>
        </div>
      )}

      {exportOpen && (
        <ExportDialog
          photoIds={photos?.filter((p) => selected.has(p.id)).map((p) => p.id) ?? []}
          onStarted={async () => {
            setExportOpen(false);
            setJobs((await api.jobs()).jobs);
          }}
          onClose={() => setExportOpen(false)}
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

      {bulkOpen && (
        <BulkEditDialog count={selected.size} facets={facets} onApply={applyBulk} onClose={() => setBulkOpen(false)} />
      )}

      {viewerIndex !== null && photos && photos[viewerIndex] && (
        <Viewer
          photos={photos}
          index={viewerIndex}
          facets={facets}
          reloadKey={reloadKey}
          lastChange={lastChange}
          onIndexChange={setViewerIndex}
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

      {settingsOpen && <SettingsDialog onClose={() => setSettingsOpen(false)} onChanged={aiChanged} />}
    </div>
  );
}
