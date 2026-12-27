import { useCallback, useEffect, useId, useState } from "react";
import { ArrowLeft, Check, Users } from "lucide-react";
import { familyApi, familyPicture, isSignedOut, type FamilyAlbum, type FamilyAlbumView, type FamilySite, type Job } from "../api";
import { familySignIn } from "../native";
import { useShareJob } from "./ShareSettings";

interface Props {
  onCopied: (albumId: number | null) => void; // photos were copied into the archive
  onOpenAlbum: (albumId: number) => void;
  onClose: () => void;
}

const photosText = (n: number) => `${n.toLocaleString()} ${n === 1 ? "photo" : "photos"}`;

/** Signing in to a family website, in a window of its own. */
export function FamilySignIn({ host, onSignedIn }: { host?: string; onSignedIn: (site: FamilySite) => void }) {
  const [address, setAddress] = useState(host ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function signIn(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    const r = await familySignIn(address.trim());
    setBusy(false);
    if (r.ok && r.site) onSignedIn(r.site);
    else if (r.error) setError(r.error);
  }

  return (
    <form className="family-sign-in" onSubmit={(e) => void signIn(e)}>
      <label className="field">
        Link from the invitation
        <input type="text" value={address} placeholder="family-photos-….workers.dev" disabled={busy}
               onChange={(e) => setAddress(e.target.value)} />
      </label>
      <p className="field-hint muted">
        A window opens where you sign in with your email and the code it sends you, the same as on the website.
      </p>
      {error && <p className="error" role="alert">{error}</p>}
      <div className="actions">
        <button className="btn primary" disabled={busy || !address.trim()}>{busy ? "Waiting for you to sign in…" : "Sign In…"}</button>
      </div>
    </form>
  );
}

/** Albums other people share with this person on their family websites:
 * look through them, and copy photos into this archive to work on. */
export default function SharedWithMe({ onCopied, onOpenAlbum, onClose }: Props) {
  const titleId = useId();
  const [sites, setSites] = useState<FamilySite[] | null>(null);
  const [albums, setAlbums] = useState<Record<string, FamilyAlbum[]>>({});
  const [signedOut, setSignedOut] = useState<string | null>(null); // a website whose sign-in ran out
  const [adding, setAdding] = useState(false);
  const [open, setOpen] = useState<{ host: string; slug: string; name: string } | null>(null);
  const [album, setAlbum] = useState<FamilyAlbumView | null>(null);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [jobId, setJobId] = useState<number | null>(null);
  const [copied, setCopied] = useState<Job | null>(null);
  const [error, setError] = useState<string | null>(null);

  const failed = useCallback((e: unknown, host: string) => {
    if (isSignedOut(e)) setSignedOut(host);
    else setError((e as Error).message);
  }, []);

  const loadAlbums = useCallback((host: string) => {
    familyApi.albums(host).then((r) => setAlbums((a) => ({ ...a, [host]: r.albums })), (e) => failed(e, host));
  }, [failed]);

  useEffect(() => {
    familyApi.sites().then((r) => {
      setSites(r.sites);
      r.sites.forEach((s) => loadAlbums(s.host));
    }, (e: Error) => setError(e.message));
  }, [loadAlbums]);

  const loadAlbum = useCallback((host: string, slug: string) => {
    familyApi.album(host, slug).then(setAlbum, (e) => failed(e, host));
  }, [failed]);

  const job = useShareJob(jobId, (done) => {
    setJobId(null);
    setCopied(done);
    setPicked(new Set());
    if (open) loadAlbum(open.host, open.slug);
    onCopied((done.result?.album_id as number | undefined) ?? null);
  });

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  function signedIn(site: FamilySite) {
    setSites((list) => [...(list ?? []).filter((s) => s.host !== site.host), site]);
    setSignedOut(null);
    setAdding(false);
    setError(null);
    loadAlbums(site.host);
    if (open?.host === site.host) loadAlbum(open.host, open.slug);
  }

  function openAlbum(host: string, a: FamilyAlbum) {
    setOpen({ host, slug: a.slug, name: a.name });
    setAlbum(null);
    setPicked(new Set());
    setCopied(null);
    setError(null);
    loadAlbum(host, a.slug);
  }

  async function copy() {
    if (!open) return;
    setError(null);
    setCopied(null);
    try {
      setJobId((await familyApi.copy(open.host, open.slug, [...picked])).job_id);
    } catch (e) {
      setError((e as Error).message);
    }
  }

  async function forget(site: FamilySite) {
    if (!window.confirm(`Sign out of “${site.title}” on this computer? Photos you copied stay in your archive.`)) return;
    setSites((await familyApi.forget(site.host)).sites);
    setSignedOut(null);
  }

  const toggle = (id: string) => setPicked((set) => {
    const next = new Set(set);
    if (!next.delete(id)) next.add(id);
    return next;
  });
  const available = album?.photos.filter((p) => !p.waiting && p.photo_id === null) ?? [];
  const copyResult = copied?.result;

  return (
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal shared-dialog" role="dialog" aria-modal="true" aria-labelledby={titleId}>
        <div className="answers-head">
          {open && (
            <button className="btn ghost icon" aria-label="All shared albums" title="All shared albums" disabled={jobId !== null}
                    onClick={() => { setOpen(null); setError(null); }}>
              <ArrowLeft size={20} aria-hidden="true" />
            </button>
          )}
          <h2 id={titleId}>{open ? open.name : "Shared with me"}</h2>
        </div>

        {signedOut && (
          <div className="pack-card">
            <strong>Sign in again</strong>
            <p className="muted">Your sign-in to the family website has run out. It lasts about a month.</p>
            <FamilySignIn key={signedOut} host={signedOut} onSignedIn={signedIn} />
          </div>
        )}

        {!open && sites !== null && (
          <>
            {sites.length === 0 || adding ? (
              <>
                <p className="muted">
                  When someone shares an album with you, sign in here to copy its photos into your archive. Restore or colorize
                  them on this computer, then send your version back to the album.
                </p>
                <FamilySignIn onSignedIn={signedIn} />
              </>
            ) : null}
            {sites.map((s) => (
              <section key={s.host} className="family-site">
                <div className="family-site-head">
                  <div><h3>{s.title}</h3><span className="muted">Signed in as {s.email}</span></div>
                  <button className="btn small ghost" onClick={() => void forget(s)}>Sign Out</button>
                </div>
                {albums[s.host]?.length === 0 && <p className="muted">Nothing is shared with you there yet.</p>}
                {!albums[s.host] && signedOut !== s.host && !error && <p className="muted">Loading albums…</p>}
                <div className="shared-albums">
                  {albums[s.host]?.map((a) => (
                    <button key={a.slug} className="cover-card" onClick={() => openAlbum(s.host, a)}>
                      <div className="cover-img album">
                        {a.cover ? <img src={familyPicture(s.host, a.cover)} alt="" loading="lazy" /> : <Users size={30} aria-hidden="true" />}
                      </div>
                      <strong>{a.name}</strong>
                      <span>{photosText(a.count)}</span>
                    </button>
                  ))}
                </div>
              </section>
            ))}
            {sites.length > 0 && !adding && (
              <div className="actions"><button className="btn" onClick={() => setAdding(true)}>Add Another Family Website…</button></div>
            )}
          </>
        )}

        {open && !album && !signedOut && !error && <p className="muted">Loading photos…</p>}
        {open && album && (
          <>
            <p className="muted">
              Choose photos to copy into your archive. The website has copies about 2,000 pixels wide, not the full-size scans.
              {!album.editable && " You can look at this album but not change it. Ask its owner to set you to “Can edit” to send photos back."}
            </p>
            <div className="shared-photos">
              {album.photos.map((p) => {
                const have = p.photo_id !== null;
                return (
                  <button key={p.id} className={`shared-photo${picked.has(p.id) ? " picked" : ""}`} disabled={have || p.waiting || jobId !== null}
                          aria-pressed={picked.has(p.id)} aria-label={p.title || p.date || "Photo"} title={p.title || p.date || undefined}
                          onClick={() => toggle(p.id)}>
                    {p.thumb && <img src={familyPicture(open.host, p.thumb)} alt="" loading="lazy" />}
                    {picked.has(p.id) && <span className="shared-check"><Check size={14} aria-hidden="true" /></span>}
                    {(have || p.waiting) && <span className="shared-tag">{have ? "In your archive" : "Just added"}</span>}
                  </button>
                );
              })}
            </div>
            {jobId !== null && <p className="muted" role="status">{job?.message || "Copying…"}</p>}
            {copied && (copied.status === "done" && copyResult ? (
              <p className={copyResult.failed ? "error" : "field-hint"} role="status">
                {photosText(copyResult.copied ?? 0)} copied into your archive.
                {copyResult.failed ? ` ${photosText(copyResult.failed)} couldn't be copied.` : ""}
              </p>
            ) : <p className="error" role="alert">{copied.error ?? "Copying was stopped."}</p>)}
          </>
        )}

        {error && <p className="error" role="alert">{error}</p>}
        <div className="actions end">
          {open && album && available.length > 0 && (
            <button className="btn ghost" disabled={jobId !== null}
                    onClick={() => setPicked(picked.size === available.length ? new Set() : new Set(available.map((p) => p.id)))}>
              {picked.size === available.length ? "Select None" : "Select All"}
            </button>
          )}
          <button className="btn" onClick={onClose}>Close</button>
          {copyResult?.album_id && picked.size === 0 ? (
            <button className="btn primary" onClick={() => onOpenAlbum(copyResult.album_id as number)}>Open the Album</button>
          ) : open && album && (
            <button className="btn primary" disabled={picked.size === 0 || jobId !== null} onClick={() => void copy()}>
              {picked.size ? `Copy ${photosText(picked.size)}` : "Copy to My Archive"}
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
