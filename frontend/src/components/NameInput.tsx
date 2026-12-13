import { useId, useMemo, useState } from "react";
import { Highlight, matchSuggestions } from "./TagInput";

interface Props {
  value: string;
  onChange: (value: string) => void;
  /** Called with a finished name: one chosen from the list (click, Tab, or arrows then Enter), or typed and entered. */
  onPick: (name: string, fromList: boolean) => void;
  suggestions: string[];
  label: string;
  placeholder?: string;
  id?: string;
  autoFocus?: boolean;
  onEscape?: () => void;
}

/** A box for one name, offering names used before. Clicking a suggestion picks it straight away. */
export default function NameInput({ value, onChange, onPick, suggestions, label, placeholder, id, autoFocus, onEscape }: Props) {
  const [open, setOpen] = useState(true);
  const [active, setActive] = useState(0);
  const [arrowed, setArrowed] = useState(false); // Enter picks the highlighted name only after the arrow keys moved to it
  const listId = useId();
  const matches = useMemo(() => matchSuggestions(value, suggestions, []), [value, suggestions]);
  const showList = open && matches.length > 0;

  function pick(name: string, fromList: boolean) {
    const n = name.trim();
    if (!n) return;
    // Use the existing spelling when a name used before matches apart from capitals.
    const known = suggestions.find((s) => s.toLowerCase() === n.toLowerCase()) ?? n;
    onChange(known);
    setOpen(false);
    onPick(known, fromList);
  }

  function onKeyDown(e: React.KeyboardEvent<HTMLInputElement>) {
    if (showList && (e.key === "ArrowDown" || e.key === "ArrowUp")) {
      e.preventDefault();
      const step = e.key === "ArrowDown" ? 1 : -1;
      setActive((i) => (i + step + matches.length) % matches.length);
      setArrowed(true);
    } else if (showList && e.key === "Tab" && !e.shiftKey) {
      e.preventDefault();
      pick(matches[active] ?? matches[0], true);
    } else if (e.key === "Enter") {
      e.preventDefault();
      if (showList && arrowed) pick(matches[active], true);
      else pick(value, false);
    } else if (e.key === "Escape") {
      if (showList) {
        e.stopPropagation(); // close the list, not the photo
        setOpen(false);
      } else onEscape?.();
    }
  }

  return (
    <div className="combo">
      <input
        id={id}
        type="text"
        role="combobox"
        value={value}
        placeholder={placeholder}
        aria-label={id ? undefined : label}
        aria-autocomplete="list"
        aria-expanded={showList}
        aria-controls={listId}
        aria-activedescendant={showList ? `${listId}-${active}` : undefined}
        autoComplete="off"
        autoFocus={autoFocus}
        onChange={(e) => {
          onChange(e.target.value);
          setOpen(true);
          setActive(0);
          setArrowed(false);
        }}
        onKeyDown={onKeyDown}
        onBlur={() => setOpen(false)}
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
              onClick={() => pick(m, true)}
            >
              <Highlight text={m} typed={value.trim()} />
              {i === active && <kbd aria-hidden="true">Tab</kbd>}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
