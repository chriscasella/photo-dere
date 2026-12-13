import { useId, useMemo, useState } from "react";

interface Props {
  values: string[];
  onChange: (values: string[]) => void;
  suggestions: string[];
  placeholder: string;
  label: string;
}

const MAX_SHOWN = 6;

/** Names already used that start with what was typed: whole name first ("Ja" → "Jack"), then any word ("Uncle Jack"). */
export function matchSuggestions(typed: string, suggestions: string[], exclude: string[]): string[] {
  const q = typed.trim().toLowerCase();
  if (!q) return [];
  const taken = new Set(exclude.map((v) => v.toLowerCase()));
  const starts: string[] = [];
  const words: string[] = [];
  for (const s of suggestions) {
    const lower = s.toLowerCase();
    if (taken.has(lower) || lower === q) continue;
    if (lower.startsWith(q)) starts.push(s);
    else if (lower.split(/[\s\-'.()]+/).some((w) => w.startsWith(q))) words.push(s);
  }
  return [...starts, ...words].slice(0, MAX_SHOWN);
}

/** Chips with a text box: type a name and press Enter, or pick a name used before (click it or press Tab). */
export default function TagInput({ values, onChange, suggestions, placeholder, label }: Props) {
  const [draft, setDraft] = useState("");
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const [arrowed, setArrowed] = useState(false); // Enter picks the highlighted name only after the arrow keys moved to it
  const listId = useId();

  // With commas ("Jack, Ma") suggest for the last name only.
  const cut = draft.lastIndexOf(",");
  const before = cut >= 0 ? draft.slice(0, cut + 1) : "";
  const current = draft.slice(cut + 1);
  const matches = useMemo(() => matchSuggestions(current, suggestions, values), [current, suggestions, values]);
  const showList = open && matches.length > 0;

  function add(names: string[]) {
    const lower = new Set(values.map((v) => v.toLowerCase()));
    const additions: string[] = [];
    for (const raw of names) {
      const n = raw.trim();
      if (!n || lower.has(n.toLowerCase())) continue;
      lower.add(n.toLowerCase());
      // Use the existing spelling when a name used before matches apart from capitals.
      additions.push(suggestions.find((s) => s.toLowerCase() === n.toLowerCase()) ?? n);
    }
    if (additions.length) onChange([...values, ...additions]);
  }

  function commit() {
    const names = draft.split(",");
    setDraft("");
    setOpen(false);
    add(names);
  }

  function choose(name: string) {
    add([...before.split(","), name]);
    setDraft("");
    setOpen(false);
  }

  function onKeyDown(e: React.KeyboardEvent<HTMLInputElement>) {
    if (showList && (e.key === "ArrowDown" || e.key === "ArrowUp")) {
      e.preventDefault();
      const step = e.key === "ArrowDown" ? 1 : -1;
      setActive((i) => (i + step + matches.length) % matches.length);
      setArrowed(true);
    } else if (showList && e.key === "Tab" && !e.shiftKey) {
      e.preventDefault();
      choose(matches[active] ?? matches[0]);
    } else if (e.key === "Enter") {
      e.preventDefault();
      if (showList && arrowed) choose(matches[active]);
      else commit();
    } else if (e.key === ",") {
      e.preventDefault();
      commit();
    } else if (e.key === "Escape" && showList) {
      e.stopPropagation(); // close the list, not the photo
      setOpen(false);
    }
  }

  return (
    <div className="tag-input">
      {values.length > 0 && (
        <ul className="chips" aria-label={`${label}: already added`}>
          {values.map((v) => (
            <li key={v} className="chip">
              <span>{v}</span>
              <button
                type="button"
                aria-label={`Remove ${v}`}
                onClick={() => onChange(values.filter((x) => x !== v))}
              >
                ×
              </button>
            </li>
          ))}
        </ul>
      )}
      <div className="tag-entry">
        <div className="combo">
          <input
            type="text"
            role="combobox"
            value={draft}
            placeholder={placeholder}
            aria-label={label}
            aria-autocomplete="list"
            aria-expanded={showList}
            aria-controls={listId}
            aria-activedescendant={showList ? `${listId}-${active}` : undefined}
            autoComplete="off"
            onChange={(e) => {
              setDraft(e.target.value);
              setOpen(true);
              setActive(0);
              setArrowed(false);
            }}
            onKeyDown={onKeyDown}
            onBlur={commit}
          />
          {showList && (
            <ul className="suggestions" id={listId} role="listbox" aria-label={`${label}: used before`}>
              {matches.map((m, i) => (
                <li
                  key={m}
                  id={`${listId}-${i}`}
                  role="option"
                  aria-selected={i === active}
                  className={i === active ? "active" : undefined}
                  onMouseDown={(e) => e.preventDefault()} // keep focus in the box
                  onMouseEnter={() => setActive(i)}
                  onClick={() => choose(m)}
                >
                  <Highlight text={m} typed={current.trim()} />
                  {i === active && <kbd aria-hidden="true">Tab</kbd>}
                </li>
              ))}
            </ul>
          )}
        </div>
        <button type="button" className="btn small" disabled={!draft.trim()} onMouseDown={(e) => e.preventDefault()} onClick={commit}>
          Add
        </button>
      </div>
    </div>
  );
}

/** Bold the part that matches what was typed. */
export function Highlight({ text, typed }: { text: string; typed: string }) {
  const lower = text.toLowerCase();
  const q = typed.toLowerCase();
  let at = lower.startsWith(q) ? 0 : -1;
  if (at < 0) {
    const m = new RegExp(`(^|[\\s\\-'.()])${q.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}`).exec(lower);
    if (m) at = m.index + m[1].length;
  }
  if (at < 0 || !q) return <span>{text}</span>;
  return (
    <span>
      {text.slice(0, at)}
      <strong>{text.slice(at, at + q.length)}</strong>
      {text.slice(at + q.length)}
    </span>
  );
}
