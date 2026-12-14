import { useCallback, useEffect, useId, useState } from "react";
import { Check, MessageSquareText, RefreshCw } from "lucide-react";
import { api, shareApi, thumbUrl, type FamilyAnswer } from "../api";

interface Props {
  canFetch: boolean; // this computer has the token
  onChanged: () => void; // a photo or the answers changed
  onOpenPhoto: (photoId: number) => void;
  onClose: () => void;
}

type Field = "who" | "when" | "place" | "story";

/** Split "Grandpa Joe, Aunt Sue and me" into names. */
export function namesIn(text: string): string[] {
  return text
    .split(/,|;|\n|\band\b|&/i)
    .map((n) => n.trim().replace(/^(the|a)\s+/i, "").replace(/[.!]+$/, ""))
    .filter((n) => n.length > 1 && n.length <= 60);
}

function when(iso: string) {
  const t = Date.parse(iso);
  return Number.isNaN(t) ? "" : new Date(t).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
}

/** What relatives wrote about photos on the family website. Each part can
 * be added to the photo with one click (and undone like any other change). */
export default function FamilyAnswers({ canFetch, onChanged, onOpenPhoto, onClose }: Props) {
  const titleId = useId();
  const [answers, setAnswers] = useState<FamilyAnswer[] | null>(null);
  const [applied, setApplied] = useState<Record<number, Field[]>>({});
  const [error, setError] = useState<string | null>(null);
  const [checking, setChecking] = useState(false);
  const [checked, setChecked] = useState<string | null>(null);

  const load = useCallback(() => shareApi.answers().then((r) => setAnswers(r.answers), (e: Error) => setError(e.message)), []);
  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  async function check() {
    setChecking(true);
    setError(null);
    try {
      const r = await shareApi.fetchAnswers();
      setChecked(r.new ? `${r.new} new ${r.new === 1 ? "answer" : "answers"}.` : "No new answers.");
      await load();
      onChanged();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setChecking(false);
    }
  }

  async function use(a: FamilyAnswer, field: Field) {
    if (!a.photo) return;
    setError(null);
    try {
      const photo = await api.photo(a.photo.id);
      if (field === "who") {
        const names = namesIn(a.who).filter((n) => !photo.people.some((p) => p.toLowerCase() === n.toLowerCase()));
        await api.updatePhoto(photo.id, { people: [...photo.people, ...names] });
      } else if (field === "when") {
        await api.updatePhoto(photo.id, { date_text: a.when });
      } else if (field === "place") {
        await api.updatePhoto(photo.id, { location: a.place });
      } else {
        const told = `${a.story}\n— ${a.from}`;
        await api.updatePhoto(photo.id, { description: photo.description ? `${photo.description}\n\n${told}` : told });
      }
      setApplied((m) => ({ ...m, [a.id]: [...(m[a.id] ?? []), field] }));
      onChanged();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  async function finish(a: FamilyAnswer, status: "used" | "dismissed") {
    setError(null);
    try {
      await shareApi.markAnswer(a.id, status);
      setAnswers((list) => list?.filter((x) => x.id !== a.id) ?? null);
      onChanged();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  const fields: { key: Field; label: string; action: string }[] = [
    { key: "who", label: "Who", action: "Add names" },
    { key: "when", label: "When", action: "Use this date" },
    { key: "place", label: "Where", action: "Use this place" },
    { key: "story", label: "Story", action: "Add to story" },
  ];

  return (
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal answers-dialog" role="dialog" aria-modal="true" aria-labelledby={titleId}>
        <div className="answers-head">
          <h2 id={titleId}>Answers from family</h2>
          <span className="spacer" />
          <button className="btn" disabled={!canFetch || checking} onClick={() => void check()}
                  title={canFetch ? "Fetch what family wrote on the website" : "Paste the Cloudflare token in Settings first"}>
            <RefreshCw size={16} aria-hidden="true" className={checking ? "spin" : undefined} /> {checking ? "Checking…" : "Check for answers"}
          </button>
        </div>
        {checked && <p className="field-hint muted" role="status">{checked}</p>}
        {error && <p className="error" role="alert">{error}</p>}

        {answers === null ? (
          <p className="muted">Loading…</p>
        ) : answers.length === 0 ? (
          <div className="answers-empty">
            <MessageSquareText size={28} aria-hidden="true" />
            <p>
              No answers waiting. When family tell you who is in a photo, or when or where it was taken, it shows up here
              after you check for answers.
            </p>
          </div>
        ) : (
          <ul className="answer-list">
            {answers.map((a) => (
              <li key={a.id} className="answer-card">
                {a.photo && !a.photo.trashed ? (
                  <button className="answer-thumb" title="Open the photo" onClick={() => onOpenPhoto(a.photo!.id)}>
                    <img src={thumbUrl(a.photo)} alt={a.photo.title || "The photo"} />
                  </button>
                ) : (
                  <div className="answer-thumb missing">{a.photo ? "In Recently deleted" : "Photo no longer shared"}</div>
                )}
                <div className="answer-body">
                  <p className="answer-from">
                    <strong>{a.from}</strong>
                    <span className="muted"> · {when(a.created_at)}{a.album ? ` · ${a.album.name}` : ""}</span>
                  </p>
                  <dl className="answer-fields">
                    {fields.filter((f) => a[f.key]).map((f) => {
                      const done = applied[a.id]?.includes(f.key);
                      return (
                        <div key={f.key} className="answer-field">
                          <dt>{f.label}</dt>
                          <dd>{a[f.key]}</dd>
                          <dd className="answer-action">
                            {done ? (
                              <span className="ok"><Check size={16} aria-hidden="true" /> Added</span>
                            ) : (
                              <button className="btn small" disabled={!a.photo} onClick={() => void use(a, f.key)}>{f.action}</button>
                            )}
                          </dd>
                        </div>
                      );
                    })}
                  </dl>
                  <div className="actions">
                    <button className="btn small" onClick={() => void finish(a, "dismissed")}>Dismiss</button>
                    <button className="btn small primary" onClick={() => void finish(a, "used")}>Done</button>
                  </div>
                </div>
              </li>
            ))}
          </ul>
        )}
        <div className="actions end">
          <button className="btn" onClick={onClose}>Close</button>
        </div>
      </div>
    </div>
  );
}
