import { useEffect, useId, useRef, useState } from "react";
import { Check, Copy, Globe, Mail, X } from "lucide-react";
import {
  addressIsNew, albumsApi, megabytes, NEW_ADDRESS_NOTE, shareApi, type Album, type AlbumPerson, type AlbumRole, type ShareStatus,
} from "../api";
import { JobProgress, useShareJob } from "./ShareSettings";

interface Props {
  album: Album;
  share: ShareStatus | null;
  onChanged: () => void; // album or sharing changed: refresh
  onOpenSettings: () => void;
  onClose: () => void;
}

const STATE_TEXT: Record<string, string> = {
  online: "Online and up to date",
  changed: "Online, with changes that aren't online yet",
  publishing: "Being put online…",
  not_published: "Not online yet",
  removing: "Being taken down…",
};

/** Who can see an album online, and putting it there (or taking it down). */
export default function ShareAlbumDialog({ album, share, onChanged, onOpenSettings, onClose }: Props) {
  const titleId = useId();
  const [people, setPeople] = useState<AlbumPerson[]>(album.shared_with ?? []);
  const [known, setKnown] = useState<AlbumPerson[]>([]);
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<AlbumRole>("viewer");
  const [error, setError] = useState<string | null>(null);
  const [includeOriginals, setIncludeOriginals] = useState(share?.albums[album.id]?.include_originals ?? true);
  const [confirm, setConfirm] = useState<{ photos: number; bytes: number } | null>(null);
  const [stopping, setStopping] = useState(false);
  const [jobId, setJobId] = useState<number | null>(share?.job?.type === "share_publish" ? share.job.id : null);
  const [copied, setCopied] = useState(false);
  const [done, setDone] = useState<string | null>(null);
  const [action, setAction] = useState<"publish" | "stop">("publish");

  const online = share?.albums[album.id];
  const job = useShareJob(jobId, (j) => {
    setJobId(null);
    if (j.status === "failed") setError(j.error);
    else if (j.status === "done") {
      setDone(action === "stop" ? "The album is no longer online." : "The album is online. Send the link to the people you shared it with.");
    }
    onChanged();
  });

  useEffect(() => {
    albumsApi.get(album.id).then((a) => setPeople(a.shared_with ?? []), (e: Error) => setError(e.message));
    albumsApi.knownPeople().then((r) => setKnown(r.people), () => {});
  }, [album.id]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      if (confirm) setConfirm(null);
      else if (stopping) setStopping(false);
      else onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [confirm, stopping, onClose]);

  // Changes are saved one after another, each on top of the last, so quick
  // adds and removes never overwrite each other.
  const latest = useRef<AlbumPerson[]>(people);
  latest.current = people;
  const saving = useRef<Promise<unknown>>(Promise.resolve());

  function savePeople(change: (current: AlbumPerson[]) => AlbumPerson[]): Promise<boolean> {
    setError(null);
    const run = saving.current.then(async () => {
      const next = change(latest.current);
      latest.current = next;
      setPeople(next);
      try {
        const a = await albumsApi.setPeople(album.id, next);
        latest.current = a.shared_with ?? next;
        setPeople(latest.current);
        onChanged();
        return true;
      } catch (e) {
        setError((e as Error).message);
        const fresh = await albumsApi.get(album.id).catch(() => null);
        if (fresh) {
          latest.current = fresh.shared_with ?? [];
          setPeople(latest.current);
        }
        return false;
      }
    });
    saving.current = run;
    return run;
  }

  async function addPerson() {
    const e = email.trim();
    if (!e) return;
    const n = name.trim() || known.find((k) => k.email === e.toLowerCase())?.name || "";
    const r = role;
    setName("");
    setEmail("");
    setRole("viewer");
    if (!(await savePeople((current) => [...current.filter((p) => p.email !== e.toLowerCase()), { email: e, name: n, role: r }]))) {
      setName(n);
      setEmail(e);
      setRole(r);
    }
  }

  async function askToPublish() {
    setError(null);
    try {
      setConfirm(await shareApi.estimate(album.id, includeOriginals));
    } catch (e) {
      setError((e as Error).message);
    }
  }

  async function publish() {
    setConfirm(null);
    setDone(null);
    setError(null);
    setAction("publish");
    try {
      setJobId((await shareApi.publish(album.id, includeOriginals)).job_id);
      onChanged();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  async function stop() {
    setStopping(false);
    setDone(null);
    setError(null);
    setAction("stop");
    try {
      const r = await shareApi.unpublish(album.id);
      if (r.job_id !== null) setJobId(r.job_id);
      else setDone("The album is no longer online.");
      onChanged();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  const connected = !!share?.connected;
  const canChange = connected && !!share?.has_token;
  const url = online?.url ?? null;
  const host = share?.url?.replace("https://", "") ?? "";
  const busy = jobId !== null;
  const isOnline = !!online && online.state !== "not_published" && online.state !== "removing";
  const editorCount = people.filter((p) => p.role === "editor").length;

  const invite = () => {
    const subject = `Photos: ${album.name}`;
    const body = [
      `I've shared the album “${album.name}” with you.`,
      "",
      `Open it here: ${url}`,
      "",
      "To sign in, type this email address and Cloudflare will email you a code to enter. You won't need a password.",
      "",
      "If you know who is in a photo, or when or where it was taken, you can tell me right there.",
    ].join("\n");
    const bcc = people.map((p) => p.email).join(",");
    window.location.href = `mailto:?bcc=${encodeURIComponent(bcc)}&subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(body)}`;
  };

  return (
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && !confirm && !stopping && onClose()}>
      <div className="modal share-dialog" role="dialog" aria-modal="true" aria-labelledby={titleId}>
        <h2 id={titleId}>Share “{album.name}” online</h2>

        {!connected ? (
          <>
            <p>
              Sharing online puts an album on a private family website. Relatives sign in with a code sent to their email
              and see only the albums you share with them.
            </p>
            <p className="muted">It needs a free Cloudflare account, set up once in Settings.</p>
            <div className="actions end">
              <button className="btn" onClick={onClose}>Cancel</button>
              <button className="btn primary" onClick={onOpenSettings}>Set Up Sharing…</button>
            </div>
          </>
        ) : (
          <>
            <p className={`share-state ${online?.state ?? "off"}`}>
              <Globe size={18} aria-hidden="true" />
              {online ? STATE_TEXT[online.state] : "Not shared online"}
              {online?.published_at && online.state !== "not_published" && (
                <span className="muted"> · {online.photo_count.toLocaleString()} photos</span>
              )}
            </p>

            <span className="field">Who can see it</span>
            {people.length === 0 && <p className="muted">Nobody yet. Add the email addresses of the people to share with.</p>}
            <ul className="people-list" aria-label="People this album is shared with">
              {people.map((p) => (
                <li key={p.email}>
                  <span>
                    <strong>{p.name || p.email}</strong>
                    {p.name && <span className="muted">{p.email}</span>}
                  </span>
                  <select className="role-select" aria-label={`What ${p.name || p.email} can do`} value={p.role ?? "viewer"}
                          onChange={(e) => {
                            const next = e.target.value as AlbumRole;
                            void savePeople((current) => current.map((x) => (x.email === p.email ? { ...x, role: next } : x)));
                          }}>
                    <option value="viewer">Can view</option>
                    <option value="editor">Can edit</option>
                  </select>
                  <button className="btn ghost icon small" aria-label={`Remove ${p.name || p.email}`} title="Remove"
                          onClick={() => void savePeople((current) => current.filter((x) => x.email !== p.email))}>
                    <X size={16} aria-hidden="true" />
                  </button>
                </li>
              ))}
            </ul>
            <div className="person-add">
              <input type="text" aria-label="Name" placeholder="Name (optional)" value={name}
                     onChange={(e) => setName(e.target.value)} />
              <input type="email" aria-label="Email address" placeholder="Email address" value={email} list={`${titleId}-known`}
                     onChange={(e) => setEmail(e.target.value)} onKeyDown={(e) => e.key === "Enter" && void addPerson()} />
              <select className="role-select" aria-label="What they can do" value={role}
                      onChange={(e) => setRole(e.target.value as AlbumRole)}>
                <option value="viewer">Can view</option>
                <option value="editor">Can edit</option>
              </select>
              <button className="btn" disabled={!email.trim()} onClick={() => void addPerson()}>Add</button>
              <datalist id={`${titleId}-known`}>
                {known.filter((k) => !people.some((p) => p.email === k.email)).map((k) => (
                  <option key={k.email} value={k.email}>{k.name}</option>
                ))}
              </datalist>
            </div>

            <p className="field-hint muted">
              <strong>Can view:</strong> see the album and send you answers. <strong>Can edit:</strong> also change
              titles, stories, dates, places and people, add photos, and take photos out of the album, right on the
              website. Their changes show online straight away and come into your archive when it syncs, where you can
              undo any of them.
            </p>

            <label className="check">
              <input type="checkbox" checked={includeOriginals} onChange={(e) => setIncludeOriginals(e.target.checked)} />
              <span>
                Include the original scans of restored or colorized photos
                <span className="muted"> — so family can compare before and after.</span>
              </span>
            </label>

            {busy && <JobProgress job={job} label="Updating the family website…" />}
            {done && !busy && <p className="field-hint ok" role="status">{done}</p>}
            {error && <p className="error" role="alert">{error}</p>}
            {!share?.has_token && (
              <p className="field-hint warn">
                This computer doesn't have the Cloudflare token, so it can't change the website.{" "}
                <button className="btn link" onClick={onOpenSettings}>Open Settings</button>
              </p>
            )}

            {isOnline && url && (
              <div className="share-link">
                <a href={url} target="_blank" rel="noreferrer">{url.replace("https://", "")}</a>
                <button className="btn small" onClick={() => {
                  void navigator.clipboard.writeText(url).then(() => {
                    setCopied(true);
                    window.setTimeout(() => setCopied(false), 2000);
                  });
                }}>
                  {copied ? <Check size={16} aria-hidden="true" /> : <Copy size={16} aria-hidden="true" />} {copied ? "Copied" : "Copy Link"}
                </button>
                <button className="btn small" disabled={!people.length} onClick={invite}>
                  <Mail size={16} aria-hidden="true" /> Email Invitation
                </button>
                {addressIsNew(share) && <p className="field-hint muted">{NEW_ADDRESS_NOTE}</p>}
              </div>
            )}

            <div className="actions end">
              {online && online.state !== "removing" && (
                <button className="btn" disabled={busy || !canChange} onClick={() => setStopping(true)}>Stop Sharing…</button>
              )}
              <span className="spacer" />
              <button className="btn" onClick={onClose}>Close</button>
              <button className="btn primary" disabled={busy || !canChange || !people.length || album.count === 0}
                      onClick={() => void askToPublish()}>
                {isOnline ? "Update Online…" : "Put Online…"}
              </button>
            </div>
          </>
        )}

        {confirm && (
          <div className="confirm-overlay" role="alertdialog" aria-modal="true" aria-labelledby={`${titleId}-confirm`}>
            <div className="modal">
              <h2 id={`${titleId}-confirm`}>Upload to the family website?</h2>
              <p>
                This puts <strong>{confirm.photos.toLocaleString()} {confirm.photos === 1 ? "photo" : "photos"}</strong>{" "}
                (up to {megabytes(confirm.bytes)}; photos already online aren't sent again) on <strong>{host}</strong>, a
                private website in your Cloudflare account.
              </p>
              <p>{people.length === 1 ? "This person" : `These ${people.length} people`} can see the album after signing in with a code sent to their email:</p>
              <ul>
                {people.map((p) => (
                  <li key={p.email}>
                    {p.name ? `${p.name} (${p.email})` : p.email}
                    {p.role === "editor" && <strong> · can edit</strong>}
                  </li>
                ))}
              </ul>
              {editorCount > 0 && (
                <p>
                  {editorCount === 1 ? "The person marked “can edit”" : `The ${editorCount} people marked “can edit”`} can
                  also change titles, stories, dates, places and people, add photos, and take photos out of the album.
                  Their changes show on the website straight away, and come into your archive when it syncs.
                </p>
              )}
              <p className="muted">
                Photos go up at viewing size, without the hidden file details (like GPS) and without your originals.
                Titles, dates, places, names and stories go with them. Photos with a place show on a map,
                pinned only roughly (to about a kilometre), never to the exact spot.
              </p>
              <div className="actions end">
                <button className="btn" onClick={() => setConfirm(null)}>Cancel</button>
                <button className="btn primary" onClick={() => void publish()}>Upload and Share</button>
              </div>
            </div>
          </div>
        )}

        {stopping && (
          <div className="confirm-overlay" role="alertdialog" aria-modal="true" aria-labelledby={`${titleId}-stop`}>
            <div className="modal">
              <h2 id={`${titleId}-stop`}>Stop sharing “{album.name}”?</h2>
              <p>The album comes off the family website, and its photo copies are removed from it. The album and its photos stay in your archive.</p>
              <div className="actions end">
                <button className="btn" onClick={() => setStopping(false)}>Cancel</button>
                <button className="btn danger" onClick={() => void stop()}>Stop Sharing</button>
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
