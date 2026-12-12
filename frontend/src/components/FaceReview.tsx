import { useEffect, useId, useMemo, useState } from "react";
import { Check } from "lucide-react";
import { faceUrl, facesApi, type FaceGroup, type FaceRef, type PersonSuggestions } from "../api";

export type ReviewTarget =
  | { kind: "person"; personId: number }
  | { kind: "group"; group: FaceGroup };

interface Props {
  target: ReviewTarget;
  names: string[]; // everyone already named, offered while typing
  onClose: () => void;
  onNamed: (summary: string) => void;
}

/** Confirm who a set of faces is: everything ticked gets the name, anything
 *  unticked is remembered as "not them" so it isn't asked about again. */
export default function FaceReview({ target, names, onClose, onNamed }: Props) {
  const titleId = useId();
  const nameId = useId();
  const listId = useId();
  const [data, setData] = useState<PersonSuggestions | null>(null);
  const [likely, setLikely] = useState<FaceRef[]>(target.kind === "group" ? target.group.faces : []);
  const [maybe, setMaybe] = useState<FaceRef[]>([]);
  const [ticked, setTicked] = useState<Set<number>>(
    () => new Set(target.kind === "group" ? target.group.faces.map((f) => f.id) : []),
  );
  const [name, setName] = useState("");
  const [loading, setLoading] = useState(target.kind === "person");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (target.kind !== "person") return;
    facesApi.suggestions(target.personId).then(
      (s) => {
        setData(s);
        setLikely(s.likely);
        setMaybe(s.maybe);
        setTicked(new Set(s.likely.map((f) => f.id)));
        setName(s.person.name);
        setLoading(false);
      },
      (e: Error) => {
        setError(e.message);
        setLoading(false);
      },
    );
  }, [target]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && !busy && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [busy, onClose]);

  const toggle = (id: number) =>
    setTicked((s) => {
      const next = new Set(s);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const chosen = ticked.size;
  const who = name.trim();
  const otherNames = useMemo(() => names.filter((n) => n.toLowerCase() !== who.toLowerCase()), [names, who]);

  async function confirm() {
    if (!who) {
      setError("Type who this is first.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      // Unticked suggestions are "not them"; unticked "less sure" ones are just left alone.
      const rejected = likely.filter((f) => !ticked.has(f.id)).map((f) => f.id);
      await facesApi.name([...ticked], who, rejected);
      onNamed(chosen ? `Named ${who} in ${chosen.toLocaleString()} ${chosen === 1 ? "photo" : "photos"}.` : "");
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  }

  const grid = (faces: FaceRef[], label: string) => (
    <div className="face-grid" role="group" aria-label={label}>
      {faces.map((f) => {
        const on = ticked.has(f.id);
        return (
          <button key={f.id} type="button" className={`face-pick${on ? " on" : ""}`} aria-pressed={on}
                  onClick={() => toggle(f.id)} title={on ? "Ticked: click if this isn't them" : "Click if this is them"}>
            <img src={faceUrl(f.id)} alt="" loading="lazy" />
            <span className="face-tick" aria-hidden="true">{on && <Check size={16} strokeWidth={3} />}</span>
          </button>
        );
      })}
    </div>
  );

  const personName = data?.person.name ?? "";
  let heading = "Who is this?";
  let lead = "These faces look like the same person. Type their name, untick any that aren't them, and confirm.";
  if (target.kind === "person") {
    heading = `Is this ${personName}?`;
    lead = data?.source === "tagged"
      ? `${personName} is named in these photos, and this face turns up in them. Untick any that aren't ${personName}.`
      : `These faces look like ${personName}. Untick any that aren't, and they won't be suggested again.`;
  }
  const empty = !loading && target.kind === "person" && likely.length === 0 && maybe.length === 0;

  return (
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && !busy && onClose()}>
      <div className="modal face-review" role="dialog" aria-modal="true" aria-labelledby={titleId}>
        <h2 id={titleId}>{loading ? "Looking…" : heading}</h2>
        {loading ? (
          <p className="muted">Finding faces that look alike…</p>
        ) : empty ? (
          <p className="lead">
            No new photos of {personName} turned up. Name {personName} on a few more faces from their photos, and
            more suggestions will follow.
          </p>
        ) : (
          <>
            <p className="muted">{lead}</p>
            {target.kind === "group" && (
              <div className="field">
                <label htmlFor={nameId}>Name</label>
                <input id={nameId} list={listId} value={name} autoFocus autoComplete="off"
                       placeholder="e.g. Aunt Rose" onChange={(e) => setName(e.target.value)}
                       onKeyDown={(e) => e.key === "Enter" && void confirm()} />
                <datalist id={listId}>{otherNames.map((n) => <option key={n} value={n} />)}</datalist>
              </div>
            )}
            <div className="face-scroll">
              {grid(likely, "Suggested faces")}
              {maybe.length > 0 && (
                <>
                  <h3 className="face-subhead">Less sure</h3>
                  <p className="muted small">These might be {personName}. Click the ones that are.</p>
                  {grid(maybe, "Less likely faces")}
                </>
              )}
            </div>
          </>
        )}
        {error && <p className="error">{error}</p>}
        <div className="actions end">
          <button className="btn" disabled={busy} onClick={onClose}>{empty ? "Close" : "Cancel"}</button>
          {!loading && !empty && (
            <button className="btn primary" disabled={busy || (chosen === 0 && target.kind === "group")} onClick={() => void confirm()}>
              {busy ? "Saving…" : chosen === 0 ? "None of these are them"
                : `${target.kind === "group" ? "Name" : "Confirm"} ${chosen.toLocaleString()} ${chosen === 1 ? "photo" : "photos"}`}
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
