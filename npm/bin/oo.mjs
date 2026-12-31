#!/usr/bin/env node
import { spawnSync } from "node:child_process";
import { existsSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = dirname(dirname(fileURLToPath(import.meta.url)));
const zipapp = join(root, "dist", "oo.pyz");

if (!existsSync(zipapp)) {
  console.error("openorange: bundled CLI archive (dist/oo.pyz) is missing. Reinstall from https://github.com/OpenOrangeAI/openorange/blob/v1.126.108/README.md#install");
  process.exit(1);
}

function findPython() {
  const candidates = [];
  if (process.env.OPENORANGE_PYTHON) candidates.push([process.env.OPENORANGE_PYTHON, []]);
  if (process.platform === "win32") {
    candidates.push(["py", ["-3"]], ["python", []], ["python3", []]);
  } else {
    candidates.push(["python3", []], ["python", []]);
  }
  for (const [cmd, prefix] of candidates) {
    const probe = spawnSync(
      cmd,
      [...prefix, "-c", "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)"],
      { stdio: "ignore" },
    );
    if (!probe.error && probe.status === 0) return [cmd, prefix];
  }
  return null;
}

const python = findPython();
if (!python) {
  console.error(
    "openorange requires Python 3.11+ on PATH (or set OPENORANGE_PYTHON).\n"
    + "Alternatives that manage Python automatically:\n"
    + "  Install the wheel with uv from https://github.com/OpenOrangeAI/openorange/blob/v1.126.108/README.md#install\n"
    + "  brew trust --formula openorangeai/tap/openorange && brew install openorangeai/tap/openorange\n"
    + "Docs: https://docs.openorange.ai",
  );
  process.exit(1);
}

const [cmd, prefix] = python;
// Keep package-manager installs immutable unless the user explicitly opts in.
const env = { ...process.env, OO_AUTO_UPDATE: process.env.OO_AUTO_UPDATE ?? "0" };
const result = spawnSync(cmd, [...prefix, zipapp, ...process.argv.slice(2)], {
  stdio: "inherit",
  env,
});

if (result.error) {
  console.error(`openorange: failed to launch ${cmd}: ${result.error.message}`);
  process.exit(1);
}
if (result.signal) {
  process.kill(process.pid, result.signal);
}
process.exit(result.status ?? 1);
