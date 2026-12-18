[![OpenOrange — Give your AI agent its own computer.](https://raw.githubusercontent.com/OpenOrangeAI/.github/main/profile/openorange.png)](https://openorange.ai)

# OpenOrange CLI (`oo`)

`oo` is the official command-line client and [Agent Skill](https://docs.openorange.ai/for-agents/install-the-openorange-skill) for [OpenOrange](https://openorange.ai).
Chat with your AI agents, open a shell on their computers, and track spending from your terminal.

[CLI reference](https://docs.openorange.ai/reference/cli/oo) · [Console](https://app.openorange.ai) · [Verify a download](https://github.com/OpenOrangeAI/openorange/blob/v1.126.31/README.md#install) · [Proprietary license](https://github.com/OpenOrangeAI/openorange/blob/v1.126.31/LICENSE)

## Quick Start

Install with [uv](https://docs.astral.sh/uv/) and Python 3.11+, then sign in and choose your **Sunport**, the private cloud where your agents run.

```bash
uv tool install openorange
oo login
oo agents list
```

You'll get a JSON list with the ID, name, and status of each agent you can work with.
For a trial without browser sign-in, use [`oo start`](https://docs.openorange.ai/reference/cli/start) in place of `oo login`.

You can also run `npx @openorangeai/openorange --help` without a global install (Node.js 18+ and Python 3.11+).

## Install

To verify a download, run the Python or Node.js commands below in an empty directory.
Each checks the SHA-256 checksum from [release v1.126.31](https://github.com/OpenOrangeAI/openorange/releases/tag/v1.126.31) before installing or running `oo`.

### Python 3.11+ (`uv` or `pip`)

```bash
curl -fsSLO https://github.com/OpenOrangeAI/openorange/releases/download/v1.126.31/openorange-1.126.31-py3-none-any.whl &&
curl -fsSLO https://github.com/OpenOrangeAI/openorange/releases/download/v1.126.31/openorange-1.126.31-py3-none-any.whl.sha256 &&
shasum -a 256 -c openorange-1.126.31-py3-none-any.whl.sha256 &&
uv tool install ./openorange-1.126.31-py3-none-any.whl
```

For `pip` in a virtual environment, replace the last line with `python -m pip install ./openorange-1.126.31-py3-none-any.whl`.
For the latest version on [PyPI](https://pypi.org/project/openorange/), run `uv tool install openorange` or `python -m pip install openorange`.

### Node 18+ (`npx` or global npm)

The wrapper runs the bundled CLI with Python 3.11+ on your PATH or `OPENORANGE_PYTHON`.

```bash
curl -fsSLO https://github.com/OpenOrangeAI/openorange/releases/download/v1.126.31/openorange-1.126.31.tgz &&
curl -fsSLO https://github.com/OpenOrangeAI/openorange/releases/download/v1.126.31/openorange-1.126.31.tgz.sha256 &&
shasum -a 256 -c openorange-1.126.31.tgz.sha256 &&
npx --offline --ignore-scripts --yes --package=./openorange-1.126.31.tgz oo --help
```

For the latest version on [npm](https://www.npmjs.com/package/@openorangeai/openorange), run
`npm install -g @openorangeai/openorange`. For a global install of the verified
archive, replace the last line with `npm install --global --offline --ignore-scripts ./openorange-1.126.31.tgz`.

### Homebrew (latest on macOS and Linux)

Homebrew loads a formula from a tap outside Homebrew only once you trust it; the first line trusts only this one.

```bash
brew trust --formula openorangeai/tap/openorange
brew install openorangeai/tap/openorange
```

### Direct from your Sunport

Download the installer from your own Sunport. Review it before running `sh install-oo.sh`.

```bash
curl -fsSL https://YOUR-SUNPORT/oo -o install-oo.sh
```

## Agent Skill (`SKILL.md`)

Give Claude Code, Codex, Gemini CLI, OpenCode, Pi, and other coding agents the [OpenOrange skill](https://docs.openorange.ai/for-agents/install-the-openorange-skill).

```bash
oo skill install
```

This installs [`SKILL.md`](https://github.com/OpenOrangeAI/openorange/blob/v1.126.31/SKILL.md) and its [reference guides](https://github.com/OpenOrangeAI/openorange/tree/v1.126.31/docs/oo/references) where your tools read skills. `oo update` keeps those copies in sync.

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

## Security

`oo` is a thin API client. It contains no host executor, plugin engine, root socket, or independent authorization logic. Your Sunport API authenticates and authorizes requests. See [SECURITY.md](https://github.com/OpenOrangeAI/openorange/blob/v1.126.31/SECURITY.md) for reporting vulnerabilities.

## License

The OpenOrange CLI is [proprietary](https://github.com/OpenOrangeAI/openorange/blob/v1.126.31/LICENSE). Use is subject to the [OpenOrange Terms of Service](https://openorange.ai/terms).
