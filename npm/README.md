# OpenOrange CLI (`oo`)

[![Website](https://img.shields.io/badge/web-openorange.ai-FF6A00)](https://openorange.ai)
[![Docs](https://img.shields.io/badge/docs-docs.openorange.ai-191817)](https://docs.openorange.ai)
[![License: Proprietary](https://img.shields.io/badge/license-proprietary-lightgrey.svg)](LICENSE)

`oo` is the official command-line client and Agent Skill for **[OpenOrange](https://openorange.ai)** — the private cloud where every AI agent gets its own computer, every model shares one API, and every dollar is traced.

Use `oo` from your terminal or from coding agents (**Claude Code**, **Codex**, **Gemini CLI**, **OpenCode**, **Pi**, **OpenClaw**, **Hermes**, **Zed / ACP**) to manage Sunports, agents, VMs, channels, secrets, models, workflows, and billing.

## Install

Run one of the following in an empty directory. The Python and Node commands verify the
download against the SHA-256 checksum from [release v1.126.18](https://github.com/OpenOrangeAI/openorange/releases/tag/v1.126.18).

### Python 3.11+ (`uv` or `pip`)

```bash
curl -fsSLO https://github.com/OpenOrangeAI/openorange/releases/download/v1.126.18/openorange-1.126.18-py3-none-any.whl &&
curl -fsSLO https://github.com/OpenOrangeAI/openorange/releases/download/v1.126.18/openorange-1.126.18-py3-none-any.whl.sha256 &&
shasum -a 256 -c openorange-1.126.18-py3-none-any.whl.sha256 &&
uv tool install ./openorange-1.126.18-py3-none-any.whl
```

For `pip` in a virtual environment, replace the last line with `python -m pip install ./openorange-1.126.18-py3-none-any.whl`.
For the latest version on PyPI, run `uv tool install openorange` or `python -m pip install openorange`.

### Node 18+ (`npx` or global npm)

The wrapper runs the bundled CLI with Python 3.11+ on your PATH or `OPENORANGE_PYTHON`.

```bash
curl -fsSLO https://github.com/OpenOrangeAI/openorange/releases/download/v1.126.18/openorange-1.126.18.tgz &&
curl -fsSLO https://github.com/OpenOrangeAI/openorange/releases/download/v1.126.18/openorange-1.126.18.tgz.sha256 &&
shasum -a 256 -c openorange-1.126.18.tgz.sha256 &&
npx --offline --ignore-scripts --yes --package=./openorange-1.126.18.tgz oo --help
```

For the latest published npm version, run `npx @openorangeai/openorange --help`
or `npm install -g @openorangeai/openorange`. For a global install of the verified
archive, replace the last line with `npm install --global --offline --ignore-scripts ./openorange-1.126.18.tgz`.

### Homebrew (latest on macOS and Linux)

```bash
brew install OpenOrangeAI/tap/openorange
```

### Direct from your Sunport

Download the installer from your own Sunport. Review it before running `sh install-oo.sh`.

```bash
curl -fsSL https://YOUR-SUNPORT/oo -o install-oo.sh
```

## Quick Start

```bash
# Sign in to your OpenOrange account and Sunport
oo login

# Or spin up a browser-free trial Sunport right from the terminal
oo start

# Install the OpenOrange Agent Skill for Claude Code, Codex, Gemini CLI, OpenCode, Pi, etc.
oo skill install

# Explore your Sunport
oo me
oo agents list
oo models list
oo billing balance
```

## Common Commands

| Area | Examples |
| --- | --- |
| **Sign in & trials** | `oo login`, `oo start`, `oo claim`, `oo auth status` |
| **Agents & chat** | `oo agents list`, `oo agents directory`, `oo agents ask <agent> "<prompt>"`, `oo agents schedules` |
| **VMs & terminals** | `oo env list`, `oo env shell <vm>`, `oo env port-forward <vm> 8080:8080`, `oo vm list` |
| **Models & billing** | `oo models list`, `oo billing balance`, `oo requests list` |
| **Secrets & access** | `oo secrets set <name>`, `oo people list`, `oo permissions list` |
| **Agent Skills & ACP** | `oo skill`, `oo skill install`, `oo acp --agent clem` |
| **Workflows** | `oo workflows check <file.toml>`, `oo workflows run <name>` |

## Agent Skill (`SKILL.md`)

This repository ships the standard [Agent Skills](https://docs.openorange.ai/for-agents/install-the-openorange-skill) definition in [`SKILL.md`](SKILL.md) and [`docs/oo/references/`](docs/oo/references/). Run `oo skill install` to install and keep it synced across your local coding agents automatically.

## Links

- **Website:** [https://openorange.ai](https://openorange.ai)
- **Documentation:** [https://docs.openorange.ai](https://docs.openorange.ai)
- **Console / Sign up:** [https://app.openorange.ai](https://app.openorange.ai)
- **Current CLI version:** `v1.126.18`

## Security

`oo` is a thin API client — it contains no host executor, plugin engine, root socket, or independent authorization logic. Every request is authenticated and authorized by your Sunport API. See [SECURITY.md](SECURITY.md) for reporting vulnerabilities.

## License

Proprietary: see [LICENSE](LICENSE). Use is under the [OpenOrange Terms of Service](https://openorange.ai/terms).
