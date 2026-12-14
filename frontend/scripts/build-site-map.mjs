// Builds the family website's map (src/siteMap.ts: the app's map, with
// Leaflet and its helpers) into one script and one stylesheet that the
// website uploads with its other files. esbuild comes with Vite.
import { build } from "esbuild";
import { fileURLToPath } from "node:url";

const out = fileURLToPath(new URL("../../backend/app/share/site/", import.meta.url));

await build({
  entryPoints: { map: fileURLToPath(new URL("../src/siteMap.ts", import.meta.url)) },
  bundle: true,
  format: "esm",
  target: "es2020",
  minify: true,
  legalComments: "eof",
  outdir: out,
  loader: { ".png": "dataurl", ".svg": "dataurl" },
  logLevel: "warning",
});
console.log("Built the website's map into", out);
