import { useId, useState } from "react";

interface Props {
  values: string[];
  onChange: (values: string[]) => void;
  suggestions: string[];
  placeholder: string;
  label: string;
}

/** Chips with a text box: type a name and press Enter (or pick a suggestion). */
export default function TagInput({ values, onChange, suggestions, placeholder, label }: Props) {
  const [draft, setDraft] = useState("");
  const listId = useId();

  function commit() {
    const names = draft.split(",").map((s) => s.trim()).filter(Boolean);
    setDraft("");
    if (!names.length) return;
    const lower = new Set(values.map((v) => v.toLowerCase()));
    const additions = names.filter((n) => {
      if (lower.has(n.toLowerCase())) return false;
      lower.add(n.toLowerCase());
      return true;
    });
    // Use the existing spelling when a suggestion matches case-insensitively.
    const canonical = additions.map(
      (n) => suggestions.find((s) => s.toLowerCase() === n.toLowerCase()) ?? n,
    );
    if (canonical.length) onChange([...values, ...canonical]);
  }

  const remaining = suggestions.filter((s) => !values.some((v) => v.toLowerCase() === s.toLowerCase()));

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
        <input
          type="text"
          value={draft}
          list={listId}
          placeholder={placeholder}
          aria-label={label}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" || e.key === ",") {
              e.preventDefault();
              commit();
            }
          }}
          onBlur={commit}
        />
        <button type="button" className="btn small" disabled={!draft.trim()} onMouseDown={(e) => e.preventDefault()} onClick={commit}>
          Add
        </button>
      </div>
      <datalist id={listId}>
        {remaining.map((s) => (
          <option key={s} value={s} />
        ))}
      </datalist>
    </div>
  );
}
