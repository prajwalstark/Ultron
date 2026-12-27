/** Runs the real server on an empty data folder and removes the folder afterwards. */
import { spawn } from "node:child_process";
import { createWriteStream, mkdirSync, mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";

const { APP, MODEL, LOG } = process.env;
const data = mkdtempSync(join(tmpdir(), "openteammate-e2e-"));
mkdirSync(dirname(LOG), { recursive: true });
const log = createWriteStream(LOG);
const backend = join(import.meta.dirname, "../../backend");
const app = spawn("uv", ["run", "--no-sync", "python", "-m", "openteammate", "serve"], {
  cwd: backend,
  env: {
    ...process.env,
    OPENTEAMMATE_DATA_DIR: data,
    OPENTEAMMATE_PORT: new URL(APP).port,
    OPENTEAMMATE_PUBLIC_URL: APP,
    OPENTEAMMATE_OLLAMA_URL: MODEL,
    OPENTEAMMATE_LOG_FORMAT: "text",
  },
});
let stopping = false;
app.stdout.pipe(log);
app.stderr.pipe(log);
app.on("close", (code) => {
  rmSync(data, { recursive: true, force: true });
  if (code && !stopping) console.error(readFileSync(LOG, "utf8").slice(-4000));
  process.exit(code ?? 0);
});
for (const signal of ["SIGTERM", "SIGINT"])
  process.on(signal, () => {
    stopping = true;
    app.kill("SIGTERM");
  });
