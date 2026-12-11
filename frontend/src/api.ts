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

export interface Job {
  id: number;
  type: string;
  status: JobStatus;
  progress: number;
  message: string;
  result: ImportResult | null;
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
