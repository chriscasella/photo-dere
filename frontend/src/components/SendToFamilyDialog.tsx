import { useCallback, useEffect, useId, useState } from "react";
import { createPortal } from "react-dom";
import { familyApi, isSignedOut, versionPreviewUrl, type FamilyAlbum, type FamilyLink, type FamilySite, type Job, type Version } from "../api";
import { FamilySignIn } from "./SharedWithMe";
import { useShareJob } from "./ShareSettings";

interface Props {
  photoId: number;
  version: Version;
  onClose: () => void;
}

/** Send the picture being looked at to an album on someone's family website:
 * as a new version of the photo it was copied from, or as a new photo. */
export default function SendToFamilyDialog({ photoId, version, onClose }: Props) {
  const titleId = useId();
  const [link, setLink] = useState<FamilyLink | null>(null);
  const [sites, setSites] = useState<FamilySite[] | null>(null);
  const [albums, setAlbums] = useState<{ site: FamilySite; album: FamilyAlbum }[]>([]);
  const [signedOut, setSignedOut] = useState<string | null>(null);
  const [target, setTarget] = useState<string>(""); // "version", or "host/slug"
  const [jobId, setJobId] = useState<number | null>(null);
  const [done, setDone] = useState<Job | null>(null);
  const [error, setError] = useState<string | null>(null);
  const isVersion = version.id !== 0;

  const load = useCallback(async () => {
    setError(null);
    try {
      const [{ sites }, { link }] = await Promise.all([familyApi.sites(), familyApi.link(photoId)]);
      setSites(sites);
      setLink(link);
      const found: { site: FamilySite; album: FamilyAlbum }[] = [];
      for (const site of sites) {
        try {
          found.push(...(await familyApi.albums(site.host)).albums.map((album) => ({ site, album })));
        } catch (e) {
          if (isSignedOut(e)) setSignedOut(site.host);
          else setError((e as Error).message);
        }
      }
      setAlbums(found);
      const linked = link && found.some((f) => f.site.host === link.host && f.album.slug === link.slug);
      setTarget((t) => t || (linked && isVersion ? "version" : found[0] ? `${found[0].site.host}/${found[0].album.slug}` : ""));
    } catch (e) {
      setError((e as Error).message);
    }
  }, [photoId, isVersion]);
  useEffect(() => void load(), [load]);

  const job = useShareJob(jobId, (j) => {
    setJobId(null);
    setDone(j);
  });

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  async function send() {
    setError(null);
    setDone(null);
    const asVersion = target === "version" && !!link;
    const [host, slug] = asVersion ? [link.host, link.slug] : target.split("/");
    try {
      setJobId((await familyApi.send(photoId, { host, slug, version_id: version.id, as_version: asVersion })).job_id);
    } catch (e) {
      setError((e as Error).message);
    }
  }

  const home = link && albums.find((a) => a.site.host === link.host && a.album.slug === link.slug);
  const sent = done?.status === "done";

  // Outside the viewer, whose dark buttons aren't for dialogs.
  return createPortal(
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal" role="dialog" aria-modal="true" aria-labelledby={titleId}>
        <h2 id={titleId}>Send to a family album</h2>
        <div className="send-preview">
          <img src={versionPreviewUrl(photoId, version.id)} alt="" />
          <p>You're sending <strong>{isVersion ? `the “${version.label}” version` : "the original scan"}</strong>.</p>
        </div>

        {signedOut && (
          <>
            <p className="muted">Your sign-in to the family website has run out. Sign in again to send this.</p>
            <FamilySignIn key={signedOut} host={signedOut} onSignedIn={() => { setSignedOut(null); void load(); }} />
          </>
        )}
        {sites?.length === 0 && (
          <>
            <p className="muted">Sign in to the family website the album is on. You need to be someone who “can edit” the album.</p>
            <FamilySignIn onSignedIn={() => void load()} />
          </>
        )}
        {sites === null && !error && <p className="muted">Loading albums…</p>}
        {sites !== null && sites.length > 0 && !signedOut && albums.length === 0 && !error && <p className="muted">Looking for albums…</p>}

        {albums.length > 0 && !sent && (
          <div className="choice-list album-choices" role="radiogroup" aria-label="Where to send it">
            {home && isVersion && (
              <label className={`choice${target === "version" ? " selected" : ""}`}>
                <input type="radio" name="target" checked={target === "version"} disabled={jobId !== null} onChange={() => setTarget("version")} />
                <span>
                  <strong>As a new version of the same photo</strong>
                  <span className="muted">In “{home.album.name}”. It shows in place of the photo there. The original scan is kept.</span>
                </span>
              </label>
            )}
            {albums.map(({ site, album }) => {
              const key = `${site.host}/${album.slug}`;
              return (
                <label key={key} className={`choice${target === key ? " selected" : ""}`}>
                  <input type="radio" name="target" checked={target === key} disabled={jobId !== null} onChange={() => setTarget(key)} />
                  <span>
                    <strong>As a new photo in “{album.name}”</strong>
                    <span className="muted">{site.title}. Its title, date, place, people and story go with it.</span>
                  </span>
                </label>
              );
            })}
          </div>
        )}

        {jobId !== null && <p className="muted" role="status">{job?.message || "Sending…"}</p>}
        {sent && (
          <p className="field-hint" role="status">
            Sent. Everyone the album is shared with can see it now, and it goes into the family archive the next time that app syncs.
          </p>
        )}
        {done && !sent && <p className="error" role="alert">{done.error ?? "Sending was stopped."}</p>}
        {error && <p className="error" role="alert">{error}</p>}
        <div className="actions end">
          <button className="btn" onClick={onClose}>{sent ? "Done" : "Close"}</button>
          {!sent && albums.length > 0 && (
            <button className="btn primary" disabled={!target || jobId !== null} onClick={() => void send()}>
              {jobId !== null ? "Sending…" : "Send"}
            </button>
          )}
        </div>
      </div>
    </div>,
    document.body,
  );
}
