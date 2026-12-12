export interface ArchiveInfo {
  root: string;
  photo_count: number;
}

export interface AppStateInfo {
  version: string;
  native: boolean;
  archive: ArchiveInfo | null;
  archive_error: string | null;
  default_archive_root: string;
}

export interface ImportResult {
  found: number;
  imported: number;
  duplicates: number;
  failed: number;
  failures: { path: string; error: string }[];
}

export type JobStatus = "queued" | "running" | "done" | "failed" | "cancelled";

export interface EditResult {
  photo_id: number;
  version_id: number;
}

export interface Job {
  id: number;
  type: "import" | "edit" | string;
  photo_id: number | null;
  status: JobStatus;
  progress: number;
  message: string;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  result: (ImportResult & Partial<EditResult> & Record<string, any>) | null;
  error: string | null;
  cancel_requested: boolean;
  created_at: string;
  finished_at: string | null;
}

export interface PhotoSummary {
  id: number;
  v: string;
  title: string;
  date: string;
  w: number | null;
  h: number | null;
  filename: string;
}

export type SortOrder = "imported" | "imported_desc" | "date";

export interface PhotoDetail {
  id: number;
  v: string;
  title: string;
  description: string;
  location: string;
  date_text: string;
  date_description: string;
  date_source: string;
  needs_info: boolean;
  people: string[];
  tags: string[];
  original_filename: string;
  source_folder: string;
  width: number | null;
  height: number | null;
  imported_at: string;
}

export type PhotoUpdate = Partial<
  Pick<PhotoDetail, "title" | "description" | "location" | "date_text" | "date_source" | "needs_info" | "people" | "tags">
>;

export interface BulkEdit {
  ids: number[];
  set?: PhotoUpdate;
  add_people?: string[];
  remove_people?: string[];
  add_tags?: string[];
  remove_tags?: string[];
}

export interface Facets {
  people: { id: number; name: string; count: number }[];
  tags: { id: number; name: string; count: number }[];
  places: { name: string; count: number }[];
  decades: { decade: number; count: number }[];
  total: number;
  trashed: number;
  missing: { date: number; story: number; flagged: number; people: number };
}

export type Missing = "" | "date" | "story" | "people" | "flagged";

export interface Filters {
  q: string;
  person: number | null;
  tag: number | null;
  decade: number | null;
  missing: Missing;
}

export const NO_FILTERS: Filters = { q: "", person: null, tag: null, decade: null, missing: "" };

export const hasFilters = (f: Filters) =>
  !!(f.q.trim() || f.person !== null || f.tag !== null || f.decade !== null || f.missing);

export interface DateReading {
  ok: boolean;
  message?: string;
  display?: string;
  description?: string;
}

export interface LastChange {
  batch_id: string;
  summary: string;
}

function photoQuery(sort: SortOrder, f: Filters) {
  const params = new URLSearchParams({ sort });
  if (f.q.trim()) params.set("q", f.q.trim());
  if (f.person !== null) params.set("person", String(f.person));
  if (f.tag !== null) params.set("tag", String(f.tag));
  if (f.decade !== null) params.set("decade", String(f.decade));
  if (f.missing) params.set("missing", f.missing);
  return params.toString();
}

export class ApiError extends Error {}

async function request<T>(method: string, url: string, body?: unknown): Promise<T> {
  let res: Response;
  try {
    res = await fetch(url, {
      method,
      headers: {
        "X-Photo-Archive": "1",
        ...(body !== undefined ? { "Content-Type": "application/json" } : {}),
      },
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new ApiError("The app isn't responding. Please close it and open it again.");
  }
  if (!res.ok) {
    let message = `Something went wrong (error ${res.status}).`;
    try {
      const data = await res.json();
      if (typeof data.detail === "string") message = data.detail;
    } catch {
      /* keep the generic message */
    }
    throw new ApiError(message);
  }
  return res.json() as Promise<T>;
}

export const api = {
  state: () => request<AppStateInfo>("GET", "/api/state"),
  chooseArchive: (path: string) => request<AppStateInfo>("POST", "/api/archive", { path }),
  retryArchive: () => request<AppStateInfo>("POST", "/api/archive/retry"),
  startImport: (paths: string[]) => request<{ job_id: number }>("POST", "/api/imports", { paths }),
  jobs: () => request<{ jobs: Job[] }>("GET", "/api/jobs"),
  cancelJob: (id: number) => request("POST", `/api/jobs/${id}/cancel`),
  dismissJob: (id: number) => request("POST", `/api/jobs/${id}/dismiss`),
  photos: (sort: SortOrder, filters: Filters = NO_FILTERS) =>
    request<{ photos: PhotoSummary[] }>("GET", `/api/photos?${photoQuery(sort, filters)}`),
  trashedPhotos: () => request<{ photos: PhotoSummary[] }>("GET", "/api/photos?trashed=true"),
  deletePhotos: (ids: number[]) => request<{ count: number }>("POST", "/api/photos/delete", { ids }),
  putBack: (ids: number[]) => request<{ count: number }>("POST", "/api/photos/put-back", { ids }),
  deleteForever: (ids: number[]) => request<{ count: number }>("POST", "/api/photos/delete-forever", { ids }),
  photo: (id: number) => request<PhotoDetail>("GET", `/api/photos/${id}`),
  updatePhoto: (id: number, changes: PhotoUpdate) => request<PhotoDetail>("PATCH", `/api/photos/${id}`, changes),
  bulkEdit: (edit: BulkEdit) => request<{ changed: number }>("POST", "/api/photos/bulk", edit),
  facets: () => request<Facets>("GET", "/api/facets"),
  parseDate: (text: string) =>
    request<DateReading>("GET", `/api/dates/parse?text=${encodeURIComponent(text)}`),
  lastChange: () => request<{ last: LastChange | null }>("GET", "/api/history/last"),
  undo: () =>
    request<{ undone: string; photo_ids: number[]; last: LastChange | null }>("POST", "/api/history/undo"),
};

export const thumbUrl = (p: PhotoSummary) => `/api/photos/${p.id}/thumb?v=${p.v}`;
export const previewUrl = (p: PhotoSummary) => `/api/photos/${p.id}/preview?v=${p.v}`;

export const isActive = (job: Job) => job.status === "queued" || job.status === "running";

// --- Versions & editing ------------------------------------------------------

export interface EditParams {
  rotate: number;
  straighten: number;
  crop: [number, number, number, number] | null;
  exposure: number;
  brightness: number;
  contrast: number;
  auto_levels: boolean;
}

export const NO_EDITS: EditParams = {
  rotate: 0,
  straighten: 0,
  crop: null,
  exposure: 0,
  brightness: 0,
  contrast: 0,
  auto_levels: false,
};

export const sameEdits = (a: EditParams, b: EditParams) => JSON.stringify(a) === JSON.stringify(b);

export interface Version {
  id: number;
  kind: "original" | "edit" | "restore" | "colorize" | "cleanup" | "upscale";
  label: string;
  width: number | null;
  height: number | null;
  is_ai: boolean;
  model: string | null;
  params: (EditParams & ColorizeParams) | null;
  base: number | null;
  created_at: string;
  shown: boolean;
}

export interface ColorizeParams {
  model?: string;
  strength?: number;
}

export interface AiModel {
  key: string;
  title: string;
  description: string;
  name: string;
}

export interface AiStatus {
  colorize: AiModel[];
  device: string;
}

export const aiApi = {
  status: () => request<AiStatus>("GET", "/api/ai"),
  colorizeCheck: (photoId: number, base: number) =>
    request<{ monochrome: boolean }>("GET", `/api/photos/${photoId}/colorize-check?base=${base}`),
  colorize: (photoId: number, base: number, model: string, strength: number) =>
    request<{ job_id: number }>("POST", `/api/photos/${photoId}/colorize`, { base, model, strength }),
};

export const versionApi = {
  list: (photoId: number) => request<{ versions: Version[] }>("GET", `/api/photos/${photoId}/versions`),
  show: (photoId: number, versionId: number) =>
    request<{ versions: Version[] }>("POST", `/api/photos/${photoId}/shown-version`, { version_id: versionId }),
  remove: (photoId: number, versionId: number) =>
    request<{ versions: Version[] }>("POST", `/api/photos/${photoId}/versions/${versionId}/remove`),
  autoStraighten: (photoId: number, base: number) =>
    request<{ angle: number }>("GET", `/api/photos/${photoId}/auto-straighten?base=${base}`),
  saveEdit: (photoId: number, base: number, params: EditParams) =>
    request<{ job_id: number }>("POST", `/api/photos/${photoId}/edits`, { base, params }),
};

export const versionPreviewUrl = (photoId: number, versionId: number) =>
  `/api/photos/${photoId}/versions/${versionId}/preview`;
export const versionThumbUrl = (photoId: number, versionId: number) =>
  `/api/photos/${photoId}/versions/${versionId}/thumb`;
export const renderUrl = (photoId: number, base: number, params: EditParams, crop: boolean, size: number) =>
  `/api/photos/${photoId}/render?${new URLSearchParams({
    base: String(base),
    params: JSON.stringify(params),
    crop: String(crop),
    size: String(Math.round(size)),
  })}`;

export async function waitForJob(jobId: number, onProgress?: (job: Job) => void): Promise<Job> {
  for (;;) {
    const { jobs } = await api.jobs();
    const job = jobs.find((j) => j.id === jobId);
    if (job) {
      onProgress?.(job);
      if (!isActive(job)) return job;
    }
    await new Promise((r) => setTimeout(r, 400));
  }
}

// --- Backup, restore, integrity check, export ----------------------------------------

export interface VerifySummary {
  checked: number;
  db_ok: boolean;
  problem_count: number;
  repaired: number;
  unresolved: number;
  checked_at: string;
}

export interface BackupStatus {
  location: string | null;
  available: boolean;
  same_drive: boolean;
  last_backup_at: string | null;
  days_since: number | null;
  last_summary: { copied: number; failed: number; photos: number; folder: string } | null;
  photos: number;
  last_verify: VerifySummary | null;
}

export interface BackupInfo {
  folder: string;
  last_backup_at: string | null;
  photos: number | null;
  complete: boolean;
}

export interface RestoreState {
  running: boolean;
  progress?: number;
  message?: string;
  error?: string | null;
  done?: boolean;
  destination?: string;
}

export interface VerifyProblem {
  photo_id: number;
  filename: string;
  problem: "missing" | "changed" | "version missing";
  repaired: boolean;
}

export const safetyApi = {
  status: () => request<BackupStatus>("GET", "/api/backup"),
  backup: (location?: string) =>
    request<{ job_id: number }>("POST", "/api/backup", location === undefined ? {} : { location }),
  verify: () => request<{ job_id: number }>("POST", "/api/verify"),
  inspectBackup: (path: string) =>
    request<BackupInfo>("GET", `/api/restore/inspect?path=${encodeURIComponent(path)}`),
  restore: (backup: string, destination: string) =>
    request<RestoreState>("POST", "/api/restore", { backup, destination }),
  restoreStatus: () => request<RestoreState>("GET", "/api/restore"),
  exportPhotos: (photoIds: number[], folder: string | null, version: "shown" | "original") =>
    request<{ job_id: number; folder: string }>("POST", "/api/exports", { photo_ids: photoIds, folder, version }),
  openFolder: (path: string) => request("POST", "/api/open-folder", { path }),
};

/** "today", "yesterday", "12 days ago" */
export function daysAgo(days: number | null): string {
  if (days === null) return "never";
  if (days <= 0) return "today";
  if (days === 1) return "yesterday";
  return `${days.toLocaleString()} days ago`;
}

export const BACKUP_REMINDER_DAYS = 30;
