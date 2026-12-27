import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const frontendDir = path.resolve(__dirname, "..");
const repoRoot = path.resolve(frontendDir, "..");
const outFile = path.join(frontendDir, "src", "api", "schema.d.ts");
const snapshotFile = path.join(frontendDir, "openapi.json");
const binName = process.platform === "win32" ? "openapi-typescript.cmd" : "openapi-typescript";
const openapiBin = path.join(frontendDir, "node_modules", ".bin", binName);

function resolveSource() {
  if (process.env.OPENAPI_URL) {
    return process.env.OPENAPI_URL;
  }
  if (process.env.VITE_API_BASE_URL) {
    return `${process.env.VITE_API_BASE_URL.replace(/\/+$/, "")}/openapi.json`;
  }

  // Default offline-friendly generation: export schema directly from FastAPI app via uv.
  const exported = execFileSync(
    "uv",
    [
      "run",
      "python",
      "-c",
      "import json; from enterprise_research_agent.api.app import app; print(json.dumps(app.openapi(), indent=2))",
    ],
    { cwd: repoRoot, encoding: "utf-8" },
  );
  fs.writeFileSync(snapshotFile, `${exported.trim()}\n`, "utf-8");
  return snapshotFile;
}

const source = resolveSource();
fs.mkdirSync(path.dirname(outFile), { recursive: true });
execFileSync(openapiBin, [source, "-o", outFile], {
  cwd: frontendDir,
  stdio: "inherit",
});
console.log(`Generated OpenAPI TypeScript types from ${source} -> ${outFile}`);
