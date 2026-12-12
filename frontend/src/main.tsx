import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import "@fontsource-variable/figtree";
import "leaflet/dist/leaflet.css";
import "./styles.css";
import { watchSystemTheme } from "./theme";

watchSystemTheme();

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
