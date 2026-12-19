import type { FeatureCollection } from "geojson";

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
  photo?: { title: string; filename: string; date: string; trashed: boolean } | null; // the photo it was for
  task_title?: string; // which AI tool (ai_edit only)
}

export interface PhotoSummary {
  id: number;
  v: string;
  title: string;
  date: string;
  year: number | null; // when it was taken (start of the date range)
  added: string; // day it was added to the archive, YYYY-MM-DD
  place: string;
  w: number | null;
  h: number | null;
  filename: string;
}

export type SortOrder = "imported" | "imported_desc" | "date";

export type PlacePrecision = "exact" | "town" | "region";

export interface MapPoint {
  lat: number;
  lon: number;
  precision: PlacePrecision;
}

export interface PhotoDetail {
  id: number;
  v: string;
  title: string;
  description: string;
  location: string;
  place: MapPoint | null;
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
  albums?: { id: number; name: string }[];
}

export type PhotoUpdate = Partial<
  Pick<PhotoDetail, "title" | "description" | "location" | "date_text" | "date_source" | "needs_info" | "people" | "tags">
> & { place?: MapPoint | Record<string, never> }; // {} takes it off the map

export interface BulkEdit {
  ids: number[];
  set?: PhotoUpdate;
  add_people?: string[];
  remove_people?: string[];
  add_tags?: string[];
  remove_tags?: string[];
}

export interface Cover {
  id: number;
  v: string;
}

export interface Facets {
  people: { id: number; name: string; count: number; cover: Cover | null; face: number | null }[];
  tags: { id: number; name: string; count: number }[];
  places: { name: string; count: number }[];
  decades: { decade: number; count: number; cover: Cover | null }[];
  total: number;
  trashed: number;
  missing: { date: number; story: number; flagged: number; people: number; place: number };
}

export type Missing = "" | "date" | "story" | "people" | "flagged" | "place";

export interface Filters {
  q: string;
  person: number | null;
  tag: number | null;
  decade: number | null;
  missing: Missing;
  album: number | null; // inside one album
}

export const NO_FILTERS: Filters = { q: "", person: null, tag: null, decade: null, missing: "", album: null };

/** Narrowing what's shown (an album isn't a filter: it's where you are). */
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
  if (f.album !== null) params.set("album", String(f.album));
  return params.toString();
}

export class ApiError extends Error {
  constructor(message: string, readonly status = 0) {
    super(message);
  }
}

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
    throw new ApiError(message, res.status);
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

export const thumbUrl = (p: { id: number; v: string }) => `/api/photos/${p.id}/thumb?v=${p.v}`;

// --- Places and the map ------------------------------------------------------------

export interface PlaceResult extends MapPoint {
  id: number;
  name: string;
  label: string; // "Lakewood, Ohio, United States"
  region: string;
  country: string;
  kind: "town" | "region" | "country";
  bbox?: [number, number, number, number]; // west, south, east, north
}

export interface MapPhoto extends MapPoint {
  id: number;
  v: string;
  title: string;
  date: string;
  year: number | null;
  place: string;
}

export interface MapLabel {
  name: string;
  lat: number;
  lon: number;
  population: number;
}

function filterParams(f: Filters) {
  const params = new URLSearchParams(photoQuery("imported", f));
  params.delete("sort");
  params.delete("missing");
  return params.toString();
}

export const mapApi = {
  search: (q: string) => request<{ places: PlaceResult[] }>("GET", `/api/places/search?q=${encodeURIComponent(q)}`),
  photos: (filters: Filters = NO_FILTERS) =>
    request<{ photos: MapPhoto[]; unplaced: number; credit: string }>("GET", `/api/map/photos?${filterParams(filters)}`),
  labels: (west: number, south: number, east: number, north: number, zoom: number) =>
    request<{ labels: MapLabel[] }>(
      "GET",
      `/api/map/labels?${new URLSearchParams({ west: String(west), south: String(south), east: String(east), north: String(north), zoom: String(zoom) })}`,
    ),
  layer: (name: string) => request<FeatureCollection>("GET", `/api/map/layers/${name}`),
};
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
  params: (EditParams & ColorizeParams & { task?: string; prompt?: string }) | null;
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

export type AiTask = "colorize" | "restore" | "restore_color" | "enhance" | "cleanup";
export type AiJobTask = AiTask | "custom"; // custom: Ask AI, a change in the person's own words
export type ColorizeMode = "faithful" | "repaint";

export interface AiTools {
  available: boolean;
  model: string | null;
  tasks: { key: AiTask; title: string }[];
  seconds: number | null;
  colorize_mode: ColorizeMode;
  prompts: Partial<Record<AiTask, string>>;
}

export interface AiStatus {
  colorize: AiModel[];
  device: string;
  tools: AiTools;
}

export interface PackVariantInfo {
  key: string;
  title: string;
  description: string;
  download_bytes: number;
  disk_bytes: number;
}

export interface PackInfo {
  key: string;
  title: string;
  description: string;
  license: string;
  sources: string[];
  needs_engine: boolean;
  installed: string | null;
  recommended: string;
  variants: PackVariantInfo[];
}

export interface PackTaskState {
  running: boolean;
  pack?: string;
  variant?: string;
  title?: string;
  source?: "internet" | "folder";
  done_bytes?: number;
  total_bytes?: number;
  file?: string;
  error?: string | null;
  finished?: boolean;
  cancelled?: boolean;
}

export interface AiModelProfile {
  id: string;
  name: string;
  diffusion_model: string;
  vae: string;
  llm: string;
  llm_vision: string;
  lora: string;
  model_args: string;
  steps: number;
  cfg_scale: number;
  flow_shift: number | null;
  sampling_method: string;
  offload: boolean;
  custom: boolean;
  missing: string[];
  seconds: number | null;
}

export interface AiSettings {
  ai_dir: string;
  free_bytes: number;
  gpu: { vendor: string; name: string; vram_gb: number | null };
  ram_gb: number;
  engine: string;
  estimate_seconds: number;
  engine_bytes: number;
  packs: PackInfo[];
  task: PackTaskState;
  models: AiModelProfile[];
  active_model: string | null;
  engine_ready: boolean;
  settings: { colorize_mode: ColorizeMode; prompts: Partial<Record<AiTask, string>> };
  default_prompts: Record<AiTask, string>;
  task_titles: Record<AiTask, string>;
  samplers: string[];
}

export type CustomModelInput = Partial<Omit<AiModelProfile, "custom" | "missing" | "seconds">> & { name: string };

export const aiSettingsApi = {
  get: () => request<AiSettings>("GET", "/api/ai/settings"),
  update: (changes: { active_model?: string; colorize_mode?: ColorizeMode; prompts?: Partial<Record<AiTask, string>> }) =>
    request<AiSettings>("PUT", "/api/ai/settings", changes),
  install: (pack: string, variant: string, folder?: string) =>
    request<AiSettings>("POST", `/api/ai/packs/${pack}/install`, { variant, folder: folder ?? null }),
  cancelInstall: () => request<{ ok: boolean }>("POST", "/api/ai/packs/cancel"),
  remove: (pack: string) => request<AiSettings>("POST", `/api/ai/packs/${pack}/remove`),
  setLocation: (path: string) => request<AiSettings>("POST", "/api/ai/location", { path }),
  saveModel: (model: CustomModelInput) => request<AiSettings>("POST", "/api/ai/models", model),
  removeModel: (id: string) => request<AiSettings>("POST", `/api/ai/models/${id}/remove`),
};

export const gigabytes = (bytes: number) =>
  bytes >= 1e9 ? `${(bytes / 1e9).toFixed(bytes >= 1e10 ? 0 : 1)} GB` : `${Math.max(1, Math.round(bytes / 1e6))} MB`;

export const aboutTime = (seconds: number) =>
  seconds < 90 ? `about ${Math.max(5, Math.round(seconds / 5) * 5)} seconds` : `about ${Math.round(seconds / 60)} minutes`;

export const aiApi = {
  status: () => request<AiStatus>("GET", "/api/ai"),
  colorizeCheck: (photoId: number, base: number) =>
    request<{ monochrome: boolean }>("GET", `/api/photos/${photoId}/colorize-check?base=${base}`),
  colorize: (photoId: number, base: number, model: string, strength: number) =>
    request<{ job_id: number }>("POST", `/api/photos/${photoId}/colorize`, { base, model, strength }),
  edit: (photoId: number, base: number, task: AiJobTask, mode?: ColorizeMode, prompt?: string) =>
    request<{ job_id: number }>("POST", `/api/photos/${photoId}/ai-edit`, { base, task, mode: mode ?? "", prompt: prompt ?? "" }),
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

// --- Faces ------------------------------------------------------------------

export interface FacesOverview {
  installed: boolean;
  photos: number;
  scanned: number;
  faces: number;
  scanning: boolean;
  job_id: number | null;
  unnamed: number;
  review: Record<string, number>; // person id -> faces suggested for them
}

export interface FaceRef {
  id: number;
  photo_id: number;
  score?: number;
}

export interface FaceGroup {
  cover: number;
  count: number;
  faces: FaceRef[];
}

export interface PersonSuggestions {
  person: { id: number; name: string };
  examples: number;
  source: "faces" | "tagged"; // tagged: guessed from photos they were named in by hand
  likely: FaceRef[];
  maybe: FaceRef[];
}

export interface PhotoFace {
  id: number;
  box: [number, number, number, number];
  ignored: boolean;
  person: { id: number; name: string } | null;
  suggestion: { id: number; name: string; score: number; likely: boolean } | null;
}

export const faceUrl = (faceId: number) => `/api/faces/${faceId}/image`;

export const facesApi = {
  overview: () => request<FacesOverview>("GET", "/api/faces"),
  scan: () => request<{ job_id: number | null }>("POST", "/api/faces/scan"),
  groups: () => request<{ groups: FaceGroup[] }>("GET", "/api/faces/groups"),
  suggestions: (personId: number) => request<PersonSuggestions>("GET", `/api/people/${personId}/suggestions`),
  ofPhoto: (photoId: number) => request<{ faces: PhotoFace[] }>("GET", `/api/photos/${photoId}/faces`),
  name: (faceIds: number[], name: string, rejectedIds: number[] = []) =>
    request<{ changed: number; photo_ids: number[] }>("POST", "/api/faces/name",
      { face_ids: faceIds, name, rejected_ids: rejectedIds }),
  reject: (faceId: number, personId: number) =>
    request<{ ok: boolean }>("POST", `/api/faces/${faceId}/reject`, { person_id: personId }),
  unname: (faceId: number) => request<{ changed: number; photo_ids: number[] }>("POST", `/api/faces/${faceId}/unname`),
  ignore: (faceId: number, ignored = true) => request<{ ok: boolean }>("POST", `/api/faces/${faceId}/ignore`, { ignored }),
};

// --- Suggesting places ------------------------------------------------------------------

export interface PhotoRef {
  id: number;
  v: string;
}

/** A name written on photos ("Grandma's house"), with its spot on the map if it has one. */
export interface KnownPlace {
  key: string;
  name: string;
  point: MapPoint | null;
  count: number;
  cover: PhotoRef;
}

export interface PlacesOverview {
  installed: boolean; // the Places pack (look-alikes); copies, folders and days work without it
  photos: number;
  looked: number;
  hashed: number;
  scanning: boolean;
  job_id: number | null;
  unplaced: number;
  places: (KnownPlace & { review: number })[];
}

/** Why a photo is thought to be at a place. */
export type PlaceWhy =
  | { kind: "copy" }
  | { kind: "day"; count: number }
  | { kind: "folder"; count: number; looks: boolean }
  | { kind: "look" };

export interface PlacePhoto extends PhotoRef {
  score: number;
  why: PlaceWhy;
}

export interface PlaceSuggestions {
  place: KnownPlace;
  likely: PlacePhoto[];
  maybe: PlacePhoto[];
}

export interface PlaceGroup {
  count: number;
  photos: PhotoRef[];
}

export interface PhotoPlaceSuggestion {
  key: string;
  name: string;
  point: MapPoint | null;
  score: number;
  likely: boolean;
  why: PlaceWhy;
}

/** A place already written on photos, offered while typing a place. */
export interface UsedPlace {
  name: string;
  count: number;
  point: MapPoint | null; // where it's usually put on the map
}

export const placesApi = {
  overview: () => request<PlacesOverview>("GET", "/api/places/known"),
  used: () => request<{ places: UsedPlace[] }>("GET", "/api/places/used"),
  scan: () => request<{ job_id: number | null }>("POST", "/api/places/scan"),
  groups: () => request<{ groups: PlaceGroup[] }>("GET", "/api/places/groups"),
  suggestions: (key: string) => request<PlaceSuggestions>("GET", `/api/places/suggestions?key=${encodeURIComponent(key)}`),
  ofPhoto: (photoId: number) => request<{ suggestion: PhotoPlaceSuggestion | null }>("GET", `/api/photos/${photoId}/place-suggestion`),
  apply: (photoIds: number[], name: string, place: MapPoint | null = null, rejectedIds: number[] = [], rejectedKey: string | null = null) =>
    request<{ changed: number; photo_ids: number[] }>("POST", "/api/places/apply",
      { photo_ids: photoIds, name, place, rejected_ids: rejectedIds, rejected_key: rejectedKey }),
  reject: (photoId: number, key: string) => request<{ ok: boolean }>("POST", `/api/photos/${photoId}/reject-place`, { key }),
};

/** "A copy of a photo taken there", for a suggestion's reason. */
export function placeWhy(why: PlaceWhy, place: string): string {
  switch (why.kind) {
    case "copy":
      return `Another copy of a photo at ${place}`;
    case "day":
      return `Taken the same day as ${why.count === 1 ? "a photo" : `${why.count} photos`} at ${place}`;
    case "folder":
      return `From the same folder as ${why.count} photos at ${place}${why.looks ? ", and looks like them" : ""}`;
    case "look":
      return `Looks like photos taken at ${place}`;
  }
}

// --- Albums ------------------------------------------------------------------------

export type AlbumRole = "viewer" | "editor";

export interface AlbumPerson {
  email: string;
  name: string;
  role?: AlbumRole; // "viewer" when missing
}

export interface Album {
  id: number;
  name: string;
  description: string;
  count: number;
  cover: Cover | null;
  people: number; // how many people it's shared with
  editors: number; // how many of them may change it on the website
  created_at: string;
  updated_at: string;
  shared_with?: AlbumPerson[]; // only when fetched on its own
}

export const albumsApi = {
  list: () => request<{ albums: Album[] }>("GET", "/api/albums"),
  get: (id: number) => request<Album>("GET", `/api/albums/${id}`),
  create: (name: string, photoIds: number[] = [], description = "") =>
    request<Album>("POST", "/api/albums", { name, description, photo_ids: photoIds }),
  update: (id: number, changes: { name?: string; description?: string; cover_photo_id?: number }) =>
    request<Album>("PATCH", `/api/albums/${id}`, changes),
  remove: (id: number) => request<{ ok: boolean }>("DELETE", `/api/albums/${id}`),
  changePhotos: (id: number, add: number[], remove: number[] = []) =>
    request<{ added: number; removed: number; album: Album }>("POST", `/api/albums/${id}/photos`, { add, remove }),
  setPeople: (id: number, people: AlbumPerson[]) => request<Album>("PUT", `/api/albums/${id}/people`, { people }),
  knownPeople: () => request<{ people: AlbumPerson[] }>("GET", "/api/albums-people"),
};

// --- Sharing albums online ------------------------------------------------------------

export type ShareState = "online" | "changed" | "publishing" | "not_published" | "removing";

export interface ShareAlbumState {
  state: ShareState;
  url: string | null;
  published_at: string | null;
  photo_count: number;
  people: number;
  include_originals: boolean;
}

export interface ShareStatus {
  connected: boolean; // the website exists
  has_token: boolean; // this computer can change it
  url: string | null;
  title: string | null;
  owners: string[];
  account: string | null;
  address_created_at: string | null; // when Cloudflare made the workers.dev address
  check_on_open: boolean;
  publishing: boolean;
  albums: Record<string, ShareAlbumState>;
  new_answers: number;
  new_conflicts: number; // website changes waiting for a choice
  has_editors: boolean; // someone can change albums on the website
  synced_at: string | null;
  uploads: "ok" | "not_enabled" | "no_permission" | "error" | "unknown"; // can editors add photos (R2)?
  job: { id: number; type: string } | null;
  token_url: string;
}

export interface WebConflict {
  id: number;
  status: "new" | "used_web" | "kept_archive";
  reason: "changed" | "unreadable";
  field: string; // title, description, date_text, place, or upload (a photo that couldn't be opened)
  label: string;
  web: string;
  archive: string;
  from: string;
  email: string;
  album: { id: number; name: string } | null;
  photo: { id: number; v: string; title: string } | null;
  created_at: string;
}

export interface FamilyAnswer {
  id: number;
  status: "new" | "used" | "dismissed";
  from: string;
  email: string;
  album: { id: number; name: string } | null;
  photo: { id: number; v: string; title: string; trashed: boolean } | null;
  who: string;
  when: string;
  place: string;
  story: string;
  created_at: string;
}

export const shareApi = {
  status: () => request<ShareStatus>("GET", "/api/share"),
  setup: (title: string, owners: string[], token?: string) =>
    request<{ job_id: number }>("POST", "/api/share/setup", { token: token || null, title, owners }),
  update: (changes: { title?: string; owners?: string[]; check_on_open?: boolean }) =>
    request<ShareStatus & { job_id: number | null }>("PATCH", "/api/share", changes),
  disconnect: (deleteSite: boolean) =>
    request<{ job_id: number | null }>("DELETE", `/api/share?delete_site=${deleteSite}&forget_token=true`),
  publishAll: () => request<{ job_id: number }>("POST", "/api/share/publish"),
  estimate: (albumId: number, includeOriginals: boolean) =>
    request<{ photos: number; bytes: number }>("GET", `/api/albums/${albumId}/share-estimate?include_originals=${includeOriginals}`),
  publish: (albumId: number, includeOriginals: boolean) =>
    request<{ job_id: number }>("POST", `/api/albums/${albumId}/publish`, { include_originals: includeOriginals }),
  unpublish: (albumId: number) => request<{ job_id: number | null }>("POST", `/api/albums/${albumId}/unpublish`),
  fetchAnswers: () => request<{ new: number; waiting: number }>("POST", "/api/share/answers/fetch"),
  answers: () => request<{ answers: FamilyAnswer[] }>("GET", "/api/share/answers"),
  markAnswer: (id: number, status: FamilyAnswer["status"]) =>
    request<{ ok: boolean }>("POST", `/api/share/answers/${id}`, { status }),
  sync: () => request<{ job_id: number }>("POST", "/api/share/sync"),
  conflicts: () => request<{ conflicts: WebConflict[] }>("GET", "/api/share/conflicts"),
  resolveConflict: (id: number, use: "web" | "archive") =>
    request<{ ok: boolean; job_id: number | null }>("POST", `/api/share/conflicts/${id}`, { use }),
  checkUploads: () => request<{ uploads: ShareStatus["uploads"]; job_id: number | null }>("POST", "/api/share/uploads/check"),
};

// --- Albums other people share with this person, on their family websites ---

export interface FamilySite {
  host: string;
  title: string;
  email: string; // signed in as
}

export interface FamilyAlbum {
  slug: string;
  name: string;
  count: number;
  cover: string | null; // a path on the website: see familyPicture
}

export interface FamilyAlbumView {
  name: string;
  editable: boolean;
  can_upload: boolean;
  photos: {
    id: string;
    title: string;
    date: string;
    thumb: string | null;
    waiting: boolean; // uploaded there, not in its owner's archive yet
    ai: boolean;
    photo_id: number | null; // this archive's copy
  }[];
}

/** Which photo on a family website a photo here was copied from. */
export interface FamilyLink {
  host: string;
  slug: string;
  photo: string;
}

export const familyPicture = (host: string, path: string) =>
  `/api/family/${host}/picture?path=${encodeURIComponent(path)}`;

export const isSignedOut = (e: unknown) => e instanceof ApiError && e.status === 401;

export const familyApi = {
  sites: () => request<{ sites: FamilySite[] }>("GET", "/api/family"),
  forget: (host: string) => request<{ sites: FamilySite[] }>("DELETE", `/api/family/${host}`),
  albums: (host: string) => request<{ albums: FamilyAlbum[] }>("GET", `/api/family/${host}/albums`),
  album: (host: string, slug: string) => request<FamilyAlbumView>("GET", `/api/family/${host}/albums/${slug}`),
  copy: (host: string, slug: string, photos: string[]) =>
    request<{ job_id: number }>("POST", `/api/family/${host}/albums/${slug}/copy`, { photos }),
  link: (photoId: number) => request<{ link: FamilyLink | null }>("GET", `/api/photos/${photoId}/family`),
  send: (photoId: number, to: { host: string; slug: string; version_id: number; as_version: boolean }) =>
    request<{ job_id: number }>("POST", `/api/photos/${photoId}/family`, to),
};

export const SHARE_JOBS = ["share_setup", "share_publish", "share_remove", "share_sync"];

/** A brand-new workers.dev address needs a while before browsers can open it. */
export const NEW_ADDRESS_NOTE =
  "This website address is brand new. Cloudflare can take a while to get it ready: until then the link may show " +
  "a \u201csecure connection\u201d error. Try again in a little while.";

export function addressIsNew(s: ShareStatus | null): boolean {
  const t = s?.address_created_at ? Date.parse(s.address_created_at) : NaN;
  return !Number.isNaN(t) && Date.now() - t < 24 * 3600 * 1000;
}

/** "3.4 MB", "820 KB": sizes of uploads, which are smaller than downloads. */
export function megabytes(bytes: number): string {
  if (bytes >= 1e9) return `${(bytes / 1e9).toFixed(1)} GB`;
  if (bytes >= 1e6) return `${Math.max(1, Math.round(bytes / 1e6)).toLocaleString()} MB`;
  return `${Math.max(1, Math.round(bytes / 1e3)).toLocaleString()} KB`;
}
