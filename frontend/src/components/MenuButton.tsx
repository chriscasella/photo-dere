import { useEffect, useRef, useState, type ReactNode } from "react";

export interface MenuItem {
  label: string;
  onSelect: () => void;
  danger?: boolean;
  disabled?: boolean;
  separatorBefore?: boolean;
}

interface Props {
  label: string; // accessible name of the button
  className?: string;
  children: ReactNode; // the button's face
  items: MenuItem[];
  align?: "left" | "right";
  up?: boolean;
  title?: string;
  disabled?: boolean;
}

/** A button that opens a short list of actions. Escape or a click outside closes it. */
export default function MenuButton({ label, className = "btn", children, items, align = "right", up, title, disabled }: Props) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => ref.current && !ref.current.contains(e.target as Node) && setOpen(false);
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.stopImmediatePropagation();
        setOpen(false);
      }
    };
    window.addEventListener("mousedown", onDown);
    window.addEventListener("keydown", onKey, true);
    ref.current?.querySelector<HTMLButtonElement>(".menu button:not(:disabled)")?.focus();
    return () => {
      window.removeEventListener("mousedown", onDown);
      window.removeEventListener("keydown", onKey, true);
    };
  }, [open]);

  return (
    <div className="menu-wrap" ref={ref}>
      <button className={className} aria-label={label} aria-haspopup="menu" aria-expanded={open} title={title ?? label}
              disabled={disabled} onClick={() => setOpen((o) => !o)}>
        {children}
      </button>
      {open && (
        <div className={`menu${align === "right" ? " right" : ""}${up ? " up" : ""}`} role="menu">
          {items.map((item) => (
            <div key={item.label} role="none">
              {item.separatorBefore && <hr />}
              <button role="menuitem" className={item.danger ? "danger" : undefined} disabled={item.disabled}
                      onClick={() => { setOpen(false); item.onSelect(); }}>
                {item.label}
              </button>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
