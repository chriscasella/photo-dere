import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import "@fontsource-variable/figtree";
import "leaflet/dist/leaflet.css";
import "./styles.css";
import { watchSystemTheme } from "./theme";
import { mapApi } from "./api";
import { setMapSource } from "./map/baseMap";

watchSystemTheme();
setMapSource(mapApi);

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
