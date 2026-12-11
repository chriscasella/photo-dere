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
  photos: (sort: SortOrder) =>
    request<{ photos: PhotoSummary[] }>("GET", `/api/photos?sort=${sort}`),
};

export const thumbUrl = (p: PhotoSummary) => `/api/photos/${p.id}/thumb?v=${p.v}`;
export const previewUrl = (p: PhotoSummary) => `/api/photos/${p.id}/preview?v=${p.v}`;

export const isActive = (job: Job) => job.status === "queued" || job.status === "running";
