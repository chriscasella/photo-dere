import { useCallback, useEffect, useRef, useState } from "react";
import { api, isActive, type AppStateInfo, type Job, type PhotoSummary, type SortOrder } from "../api";
import { pickFiles, pickFolder } from "../native";
import JobPanel from "./JobPanel";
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
  const [sort, setSort] = useState<SortOrder>(() => (localStorage.getItem("sort") as SortOrder) || "imported");
  const [sizeIndex, setSizeIndex] = useState(() => Number(localStorage.getItem("tileSize") ?? 1));
  const [viewerIndex, setViewerIndex] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);

  const reloadPhotos = useCallback(() => {
    api.photos(sort).then((r) => setPhotos(r.photos), (e: Error) => setError(e.message));
  }, [sort]);

  useEffect(reloadPhotos, [reloadPhotos]);
  useEffect(() => localStorage.setItem("sort", sort), [sort]);
  useEffect(() => localStorage.setItem("tileSize", String(sizeIndex)), [sizeIndex]);

  // Poll background jobs; refresh the grid as imports add photos.
  const lastReload = useRef(0);
  const wasActive = useRef(false);
  useEffect(() => {
    let stopped = false;
    const tick = async () => {
      try {
        const { jobs } = await api.jobs();
        if (stopped) return;
        setJobs(jobs);
        const active = jobs.some(isActive);
        const now = Date.now();
        if ((active && now - lastReload.current > 2500) || (!active && wasActive.current)) {
          lastReload.current = now;
          reloadPhotos();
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
  }, [reloadPhotos]);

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

  const count = photos?.length ?? 0;

  return (
    <div className="library">
      <header className="toolbar">
        <div className="toolbar-title">
          <h1>Family Photo Archive</h1>
          <span className="muted">{count.toLocaleString()} {count === 1 ? "photo" : "photos"}</span>
        </div>
        <div className="toolbar-controls">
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
          <button className="btn" onClick={addFiles}>Add Photos…</button>
          <button className="btn primary" onClick={addFolder}>Add a Folder…</button>
        </div>
      </header>

      {error && (
        <div className="banner error-banner">
          <span>{error}</span>
          <button className="btn small" onClick={() => setError(null)}>OK</button>
        </div>
      )}

      <JobPanel
        jobs={jobs}
        onCancel={(id) => api.cancelJob(id).catch(() => {})}
        onDismiss={(id) => {
          setJobs((js) => js.filter((j) => j.id !== id));
          api.dismissJob(id).catch(() => {});
        }}
      />

      {photos === null ? (
        <div className="center-fill muted">Loading photos…</div>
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
        <PhotoGrid photos={photos} tileSize={SIZES[sizeIndex] ?? SIZES[1]} onOpen={setViewerIndex} />
      )}

      {viewerIndex !== null && photos && photos[viewerIndex] && (
        <Viewer
          photos={photos}
          index={viewerIndex}
          onIndexChange={setViewerIndex}
          onClose={() => setViewerIndex(null)}
        />
      )}
    </div>
  );
}
