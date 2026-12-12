import { useState } from "react";
import { api, type AppStateInfo } from "../api";
import { pickFolder } from "../native";
import { parentOf } from "../paths";
import RestoreDialog from "./RestoreDialog";

const CLOUD_SYNC = /onedrive|dropbox|google drive|icloud/i;

interface Props {
  info: AppStateInfo;
  onChange: (info: AppStateInfo) => void;
}

export default function SetupScreen({ info, onChange }: Props) {
  const [location, setLocation] = useState(info.default_archive_root);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [restoring, setRestoring] = useState(false);
  const restoreDialog = restoring && (
    <RestoreDialog
      suggestedParent={parentOf(info.default_archive_root)}
      onDone={() => window.location.reload()}
      onClose={() => setRestoring(false)}
    />
  );

  async function run(action: () => Promise<AppStateInfo>) {
    setBusy(true);
    setError(null);
    try {
      onChange(await action());
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function chooseLocation() {
    const parent = await pickFolder();
    if (parent) setLocation(joinPath(parent, "Family Archive"));
  }

  async function openExisting() {
    const folder = await pickFolder();
    if (folder) await run(() => api.chooseArchive(folder));
  }

  if (info.archive_error) {
    return (
      <div className="center-screen">
        <div className="card">
          <h1>We can't find your photos</h1>
          <p className="lead">{info.archive_error}</p>
          {error && <p className="error">{error}</p>}
          <div className="actions">
            <button className="btn primary" disabled={busy} onClick={() => run(api.retryArchive)}>
              Try Again
            </button>
            <button className="btn" disabled={busy} onClick={openExisting}>
              Find My Archive…
            </button>
            <button className="btn" disabled={busy} onClick={() => setRestoring(true)}>
              Restore from a Backup…
            </button>
          </div>
        </div>
        {restoreDialog}
      </div>
    );
  }

  return (
    <div className="center-screen">
      <div className="card">
        <h1>Welcome to Family Photo Archive</h1>
        <p className="lead">
          First, choose where your archive will be kept. Your scanned photos are copied there and
          kept safe — the app never changes or deletes them.
        </p>

        <label className="field-label">Your archive will be created here:</label>
        <div className="path-box">{location}</div>
        {CLOUD_SYNC.test(location) && (
          <p className="warning">
            This folder looks like it's inside a cloud sync service. For a large photo archive we
            recommend a regular folder on this computer or on an external drive.
          </p>
        )}
        {error && <p className="error">{error}</p>}

        <div className="actions">
          <button className="btn primary" disabled={busy} onClick={() => run(() => api.chooseArchive(location))}>
            {busy ? "Setting up…" : "Create My Archive"}
          </button>
          <button className="btn" disabled={busy} onClick={chooseLocation}>
            Choose a Different Place…
          </button>
        </div>

        <hr />
        <p className="muted">Already have an archive from this app (for example, on an external drive)?</p>
        <button className="btn link" disabled={busy} onClick={openExisting}>
          Open an Existing Archive…
        </button>
        <p className="muted">Setting up a new computer, or lost your archive?</p>
        <button className="btn link" disabled={busy} onClick={() => setRestoring(true)}>
          Restore from a Backup…
        </button>
      </div>
      {restoreDialog}
    </div>
  );
}

function joinPath(parent: string, child: string) {
  return parent.endsWith("\\") || parent.endsWith("/") ? parent + child : `${parent}\\${child}`;
}
