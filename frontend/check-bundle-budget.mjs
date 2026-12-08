import { readFileSync } from "node:fs";
import { join } from "node:path";
import { gzipSync } from "node:zlib";

const dist = process.argv[2] ?? "dist";
const manifest = JSON.parse(
  readFileSync(join(dist, ".vite", "manifest.json"), "utf8"),
);
const overview = "src/pages/OverviewAnalyticsPage.tsx";
const charts = ["CategoryChart", "BudgetChart", "ShareChart"];

function staticImports(key, seen = new Set()) {
  if (seen.has(key)) return seen;
  if (!manifest[key]) throw new Error(`Missing manifest entry: ${key}`);
  seen.add(key);
  for (const imported of manifest[key].imports ?? [])
    staticImports(imported, seen);
  return seen;
}

function check(label, keys, exclude, limit) {
  const files = new Set(
    [...keys]
      .filter((key) => !exclude.has(key))
      .map((key) => manifest[key].file),
  );
  const bytes = [...files].reduce(
    (size, file) => size + gzipSync(readFileSync(join(dist, file))).length,
    0,
  );
  console.log(`${label}: ${(bytes / 1000).toFixed(2)} / ${limit} kB gzip`);
  if (bytes > limit * 1000) process.exitCode = 1;
}

const initial = staticImports("index.html");
const page = staticImports(overview);
const loaded = new Set([...initial, ...page]);
const recharts = Object.keys(manifest).find(
  (key) => manifest[key].name === "recharts",
);
if (!recharts || loaded.has(recharts) || initial.has(overview)) {
  throw new Error(
    "Overview and Recharts must stay out of their parent bundles.",
  );
}
check("Initial JavaScript", initial, new Set(), 125);
check("Overview incremental JavaScript", page, initial, 5);
for (const chart of charts) {
  const key = `src/components/charts/${chart}.tsx`;
  const files = staticImports(key);
  if (
    loaded.has(key) ||
    !manifest[overview].dynamicImports?.includes(key) ||
    !files.has(recharts)
  ) {
    throw new Error(`${chart} must load on demand with Recharts.`);
  }
  check(`${chart} incremental JavaScript`, files, loaded, 145);
}
