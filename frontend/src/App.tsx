import { useCallback, useEffect, useState } from "react";
import { api, type AppStateInfo } from "./api";
import SetupScreen from "./components/SetupScreen";
import Library from "./components/Library";

export default function App() {
  const [info, setInfo] = useState<AppStateInfo | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    setError(null);
    api.state().then(setInfo, (e: Error) => setError(e.message));
  }, []);

  useEffect(load, [load]);

  if (error) {
    return (
      <div className="center-screen">
        <div className="card">
          <h1>Something went wrong</h1>
          <p className="lead">{error}</p>
          <button className="btn primary" onClick={load}>Try Again</button>
        </div>
      </div>
    );
  }
  if (!info) return <div className="center-screen"><p className="muted">Opening…</p></div>;
  if (!info.archive) return <SetupScreen info={info} onChange={setInfo} />;
  return <Library info={info} onInfoChange={setInfo} />;
}
