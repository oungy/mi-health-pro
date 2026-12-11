import { build } from "electron-builder";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import path from "node:path";

const desktop = path.dirname(fileURLToPath(import.meta.url));
const root = path.dirname(desktop);
const scratch = path.join(root, ".run", "desktop-build");
const python = process.env.MIHP_BUILD_PYTHON || path.join(scratch, "venv", "Scripts", "python.exe");

function run(executable, args, cwd) {
  const result = spawnSync(executable, args, { cwd, stdio: "inherit", windowsHide: true });
  if (result.error) throw result.error;
  if (result.status !== 0) throw new Error(`${executable} exited with code ${result.status}`);
}

if (process.platform !== "win32" || process.arch !== "x64") {
  throw new Error("Build the Windows x64 release with 64-bit Node.js on Windows.");
}
run(process.execPath, [process.env.npm_execpath, "run", "build"], path.join(root, "frontend"));
run(python, [
  "-m", "PyInstaller", "--noconfirm", "--onedir", "--name", "mihp-backend",
  "--paths", path.join(root, "backend"),
  "--collect-data", "tzdata", "--copy-metadata", "mcp",
  "--distpath", path.join(scratch, "frozen"),
  "--workpath", path.join(scratch, "work"),
  "--specpath", scratch,
  path.join(desktop, "backend_entry.py"),
], root);
run(python, [path.join(desktop, "collect_notices.py"), path.join(root, "frontend"), path.join(scratch, "runtime-notices.txt")], root);

await build({ x64: true, win: [], publish: "never", projectDir: desktop });
