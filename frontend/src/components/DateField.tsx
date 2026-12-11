import { useEffect, useState } from "react";
import { api, type DateReading } from "../api";

interface Props {
  value: string;
  onChange: (value: string) => void;
  onCommit?: () => void;
  error?: string | null;
  id?: string;
}

/** Free-text date with a live "Understood as…" reading underneath. */
export default function DateField({ value, onChange, onCommit, error, id }: Props) {
  const [reading, setReading] = useState<DateReading | null>(null);

  useEffect(() => {
    if (!value.trim()) {
      setReading(null);
      return;
    }
    let cancelled = false;
    const timer = window.setTimeout(() => {
      api.parseDate(value).then((r) => !cancelled && setReading(r), () => {});
    }, 250);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [value]);

  return (
    <div className="date-field">
      <input
        id={id}
        type="text"
        value={value}
        placeholder="e.g. 1952, Summer 1965, 1940s, Circa 1938"
        onChange={(e) => onChange(e.target.value)}
        onBlur={onCommit}
        onKeyDown={(e) => e.key === "Enter" && (e.target as HTMLInputElement).blur()}
      />
      {error ? (
        <p className="field-hint bad">{error}</p>
      ) : reading ? (
        reading.ok ? (
          <p className="field-hint ok">Understood as: {reading.description}</p>
        ) : (
          <p className="field-hint warn">{reading.message}</p>
        )
      ) : (
        <p className="field-hint muted">Rough dates are fine — even just a decade.</p>
      )}
    </div>
  );
}
