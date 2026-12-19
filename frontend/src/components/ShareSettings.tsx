import { useCallback, useEffect, useRef, useState } from "react";
import { ExternalLink } from "lucide-react";
import { addressIsNew, api, NEW_ADDRESS_NOTE, shareApi, type Job, type ShareStatus } from "../api";

/** Watch one of the website's background jobs until it finishes. */
export function useShareJob(jobId: number | null, onDone: (job: Job) => void) {
  const [job, setJob] = useState<Job | null>(null);
  useEffect(() => {
    if (jobId === null) {
      setJob(null);
      return;
    }
    let stopped = false;
    const tick = async () => {
      try {
        const found = (await api.jobs()).jobs.find((j) => j.id === jobId) ?? null;
        if (stopped) return;
        setJob(found);
        if (found && found.status !== "queued" && found.status !== "running") {
          stopped = true;
          onDone(found);
        }
      } catch {
        /* next tick */
      }
    };
    void tick();
    const id = window.setInterval(() => !stopped && void tick(), 1000);
    return () => {
      stopped = true;
      window.clearInterval(id);
    };
  }, [jobId]);
  return job;
}

export function JobProgress({ job, label }: { job: Job | null; label: string }) {
  const pct = Math.round((job?.progress ?? 0) * 100);
  return (
    <div className="install-progress" role="status">
      <strong>{job?.message || label}</strong>
      <div className="progress" role="progressbar" aria-label={label} aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}>
        <div className="progress-fill" style={{ width: `${pct}%` }} />
      </div>
      <span className="muted">You can keep using the app while this finishes.</span>
    </div>
  );
}

const emails = (text: string) => text.split(/[\s,;]+/).map((e) => e.trim()).filter(Boolean);

/** Settings → Sharing online: connect the app to a free Cloudflare account,
 * which hosts a private website for the albums you share. */
export default function ShareSettings({ onChanged, scrollTo }: { onChanged?: () => void; scrollTo?: boolean }) {
  const [s, setS] = useState<ShareStatus | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [token, setToken] = useState("");
  const [title, setTitle] = useState("");
  const [owners, setOwners] = useState("");
  const [jobId, setJobId] = useState<number | null>(null);
  const [lastJob, setLastJob] = useState<Job | null>(null);
  const [disconnecting, setDisconnecting] = useState(false);
  const [editing, setEditing] = useState(false);
  const section = useRef<HTMLElement>(null);
  const loaded = !!s;
  useEffect(() => {
    if (scrollTo && loaded) section.current?.scrollIntoView({ block: "start" });
  }, [scrollTo, loaded]);

  const load = useCallback(async () => {
    try {
      const next = await shareApi.status();
      setS(next);
      setTitle((t) => t || next.title || "Family Photos");
      setOwners((o) => o || next.owners.join(", "));
      if (next.job && (next.job.type === "share_setup" || next.job.type === "share_remove")) setJobId(next.job.id);
    } catch (e) {
      setError((e as Error).message);
    }
  }, []);
  useEffect(() => {
    void load();
  }, [load]);

  const job = useShareJob(jobId, (done) => {
    setJobId(null);
    setLastJob(done);
    setToken("");
    void load();
    onChanged?.();
  });

  async function act(fn: () => Promise<{ job_id: number | null }>) {
    setError(null);
    setLastJob(null);
    try {
      const r = await fn();
      if (r.job_id !== null) setJobId(r.job_id);
      else void load();
      onChanged?.();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  if (!s) return error ? <section className="settings-section"><h3>Sharing online</h3><p className="error">{error}</p></section> : null;

  const busy = jobId !== null;
  const failed = lastJob?.status === "failed" ? lastJob.error : null;
  const connect = () => act(() => shareApi.setup(title, emails(owners), token.trim() || undefined));

  return (
    <section className="settings-section share-settings" ref={section}>
      <h3>Sharing online</h3>
      {busy ? (
        <JobProgress job={job} label={job?.type === "share_remove" ? "Taking the family website down…" : "Setting up the family website…"} />
      ) : s.connected ? (
        <>
          <p className="muted">
            Albums you share go on a private website. Only the people you share an album with can see it, after signing in
            with a code sent to their email. Your archive stays on this computer; the website holds copies of the shared photos.
          </p>
          <dl className="facts">
            <dt>Website</dt>
            <dd><a href={s.url ?? undefined} target="_blank" rel="noreferrer">{s.url?.replace("https://", "")}</a></dd>
            <dt>Name</dt>
            <dd>{s.title}</dd>
            <dt>You</dt>
            <dd>{s.owners.join(", ")} <span className="muted">(can see every shared album)</span></dd>
            <dt>Cloudflare</dt>
            <dd>{s.account}</dd>
          </dl>
          {lastJob?.status === "done" && lastJob.type === "share_setup" && (
            <p className="field-hint ok" role="status">The family website is ready. Open an album and choose Share online.</p>
          )}
          {addressIsNew(s) && <p className="field-hint muted">{NEW_ADDRESS_NOTE}</p>}
          {failed && <p className="error" role="alert">{failed}</p>}
          {!s.has_token && (
            <div className="pack-card">
              <strong>This computer doesn't have the Cloudflare token</strong>
              <p className="muted">
                The website stays online, but the app can't change it until you paste the token again. If you no longer
                have it, <a href={s.token_url} target="_blank" rel="noreferrer">make a new token</a>.
              </p>
              <TokenField value={token} onChange={setToken} />
              <div className="actions">
                <button className="btn primary" disabled={!token.trim()} onClick={connect}>Connect</button>
              </div>
            </div>
          )}
          {editing ? (
            <div className="pack-card">
              <label className="field" htmlFor="share-title">Website name</label>
              <input id="share-title" type="text" value={title} maxLength={80} onChange={(e) => setTitle(e.target.value)} />
              <label className="field" htmlFor="share-owners">Your email address</label>
              <input id="share-owners" type="text" value={owners} onChange={(e) => setOwners(e.target.value)}
                     placeholder="you@example.com" />
              <p className="field-hint muted">Separate several with commas. These addresses can see every shared album.</p>
              <div className="actions end">
                <button className="btn" onClick={() => setEditing(false)}>Cancel</button>
                <button className="btn primary" disabled={!s.has_token} onClick={async () => {
                  setEditing(false);
                  await act(() => shareApi.update({ title, owners: emails(owners) }));
                }}>Save</button>
              </div>
            </div>
          ) : (
            <label className="check">
              <input type="checkbox" checked={s.check_on_open} disabled={!s.has_token}
                     onChange={(e) => act(async () => ({ ...(await shareApi.update({ check_on_open: e.target.checked })), job_id: null }))} />
              <span>
                Check the website for answers from family when the app opens
                <span className="muted">
                  {" "}— and, while the app is open, for changes from people who can edit an album, every 10 minutes.
                  Otherwise, check from Albums.
                </span>
              </span>
            </label>
          )}
          {s.has_token && !editing && (
            <div className="pack-card uploads-card">
              <strong>Photos added by family</strong>
              {s.uploads === "ok" ? (
                <p className="muted">
                  People who can edit an album can add photos to it on the website. Cloudflare keeps them (in its R2
                  storage) only until this app brings them into your archive, then they're deleted there. Anything left
                  behind is deleted after 30 days.
                </p>
              ) : (
                <>
                  <p className="muted">
                    People who can edit an album can already change its details on the website. To let them add photos
                    too, the website needs Cloudflare's storage, called R2:
                  </p>
                  <ol className="share-steps">
                    <li>
                      <strong>Turn on R2.</strong> In the Cloudflare dashboard, open <em>R2 Object Storage</em> and follow
                      the steps. Cloudflare asks for a payment method even for its free allowance (10 GB a month).
                      Photos only wait there until this app collects them, so they use a tiny part of it.
                    </li>
                    <li>
                      <strong>Ask Cloudflare to tell you about charges.</strong> In the dashboard, open{" "}
                      <em>Notifications</em> and add a billing notification, so you'd hear if anything were ever charged.
                    </li>
                    {s.uploads === "no_permission" && (
                      <li>
                        <strong>Let the token use R2.</strong> In Cloudflare, open <em>My Profile</em>, <em>API Tokens</em>,
                        edit this app's token and add <em>Account, Workers R2 Storage, Edit</em>. Or{" "}
                        <a href={s.token_url} target="_blank" rel="noreferrer">make a new token</a> and paste it here.
                      </li>
                    )}
                    <li>Come back and press <strong>Check Again</strong>.</li>
                  </ol>
                  {s.uploads === "not_enabled" && <p className="field-hint muted" role="status">R2 isn't turned on in this Cloudflare account yet.</p>}
                  {s.uploads === "no_permission" && <p className="field-hint warn" role="status">The token isn't allowed to use R2 yet.</p>}
                </>
              )}
              <div className="actions">
                <button className="btn" onClick={() => act(() => shareApi.checkUploads())}>Check Again</button>
              </div>
            </div>
          )}
          {error && <p className="error" role="alert">{error}</p>}
          <div className="actions">
            {!editing && <button className="btn" disabled={!s.has_token} onClick={() => setEditing(true)}>Change Name or Email…</button>}
            <button className="btn" onClick={() => setDisconnecting(true)}>Stop Sharing Online…</button>
          </div>
        </>
      ) : (
        <>
          <p className="muted">
            Share albums with family on a private website. Relatives open a link, sign in with a code sent to their email,
            and see only the albums you shared with them. They can also tell you who is in a photo, or when and where it
            was taken. It runs on a free Cloudflare account (free for up to 50 people). Your archive stays on this
            computer; the website holds copies of the photos you share.
          </p>
          <ol className="share-steps">
            <li>
              <strong>Make a free Cloudflare account.</strong>{" "}
              <a href="https://dash.cloudflare.com/sign-up" target="_blank" rel="noreferrer">
                Sign up at cloudflare.com <ExternalLink size={14} aria-hidden="true" />
              </a>
            </li>
            <li>
              <strong>Turn on Zero Trust.</strong> In the Cloudflare dashboard, open <em>Zero Trust</em>, choose a team name, and
              pick the <em>Free</em> plan. This is what lets relatives sign in with an email code.
            </li>
            <li>
              <strong>Make a token for this app.</strong>{" "}
              <a href={s.token_url} target="_blank" rel="noreferrer">
                Open the token page <ExternalLink size={14} aria-hidden="true" />
              </a>
              {" "}— the permissions are filled in. Press <em>Continue to summary</em>, then <em>Create Token</em>, and copy it.
            </li>
            <li>
              <strong>Paste it here and connect.</strong>
              <TokenField value={token} onChange={setToken} />
              <label className="field" htmlFor="share-title">Website name</label>
              <input id="share-title" type="text" value={title} maxLength={80} onChange={(e) => setTitle(e.target.value)} />
              <label className="field" htmlFor="share-owners">Your email address</label>
              <input id="share-owners" type="text" value={owners} onChange={(e) => setOwners(e.target.value)}
                     placeholder="you@example.com" />
              <p className="field-hint muted">You'll see every shared album when you sign in with this address.</p>
            </li>
          </ol>
          {failed && <p className="error" role="alert">{failed}</p>}
          {error && <p className="error" role="alert">{error}</p>}
          <p className="field-hint muted">
            The token is kept on this computer only, locked to your Windows account. It is not put in the archive or its backups.
          </p>
          <div className="actions">
            <button className="btn primary" disabled={!(token.trim() || s.has_token) || !emails(owners).length || !title.trim()} onClick={connect}>
              Connect to Cloudflare
            </button>
          </div>
        </>
      )}

      {disconnecting && (
        <div className="confirm-overlay" role="alertdialog" aria-modal="true" aria-labelledby="share-off-title">
          <div className="modal">
            <h2 id="share-off-title">Stop sharing online?</h2>
            <p>
              <strong>Take the website down</strong> removes every shared album, the photo copies and any answers not yet
              fetched from Cloudflare. Nobody will be able to open the albums any more. Your archive isn't touched.
            </p>
            <p className="muted">
              Or just <strong>forget the token</strong> on this computer: the website stays as it is, and you can paste the
              token again later (for example on a new computer).
            </p>
            <div className="actions end">
              <button className="btn" onClick={() => setDisconnecting(false)}>Cancel</button>
              <button className="btn" onClick={() => {
                setDisconnecting(false);
                void act(() => shareApi.disconnect(false));
              }}>Forget the Token</button>
              <button className="btn danger" disabled={!s.has_token} onClick={() => {
                setDisconnecting(false);
                void act(() => shareApi.disconnect(true));
              }}>Take the Website Down</button>
            </div>
          </div>
        </div>
      )}
    </section>
  );
}

function TokenField({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  return (
    <>
      <label className="field" htmlFor="share-token">Cloudflare token</label>
      <input id="share-token" type="password" autoComplete="off" spellCheck={false} value={value}
             onChange={(e) => onChange(e.target.value)} placeholder="Paste the token here" />
    </>
  );
}
