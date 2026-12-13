# vmloom

One MCP server for VirtualBox and VMware (supported in v0.1.1), with experimental adapters for libvirt/QEMU, Hyper-V and Proxmox; the AI sees only three meta-tools instead of 26 separate tools, a permission ceiling only a human can raise, and outcomes explicitly marked `verified`, `completed_unverified` or `planned`.

<!-- mcp-name: io.github.fkmott/vmloom -->

```bash
pip install vmloom
# Or run without installing (requires uv):
uvx vmloom
```

[Website](https://fkmott.github.io/vmloom/) · [Français](README.fr.md) · [Documentation](docs/getting-started.md) · [Security](SECURITY.md) · [Changelog](CHANGELOG.md)

**v0.1.1 supported scope (unchanged from v0.1.0): VirtualBox and VMware Workstation/Player.** Real-machine validation was performed for v0.1.0 with VirtualBox and VMware Workstation; VMware Player was not validated separately. Adapters for libvirt/QEMU, Hyper-V and Proxmox VE are experimental and are not covered by v0.1.1's support or compatibility guarantee.

[![CI](https://github.com/fkmott/vmloom/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/fkmott/vmloom/actions/workflows/ci.yml)
[![PyPI version](https://img.shields.io/pypi/v/vmloom)](https://pypi.org/project/vmloom/)
[![Python versions](https://img.shields.io/pypi/pyversions/vmloom)](https://pypi.org/project/vmloom/)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)](https://www.python.org/)
[![Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-green.svg)](LICENSE)

## Why vmloom

- **Code Mode.** The AI sees only three meta-tools (`search`, `get_schema`, `execute`) and writes a short script that chains typed tools (`vm_list`, `vm_start`, `snapshot_take`, `vm_health`, …). Fewer tokens, fewer round trips, one safe place to enforce rules.
- **Safe by default.** Three permission modes — `read` (default) < `exec` < `full`. The ceiling can only be raised by a human, in a terminal, with a typed confirmation. Per-VM allow-lists and ceilings, a rate limit on changes, a dry-run for every action, and an audit log.
- **Honest results.** Every action returns `verified`, `completed_unverified` or `planned`. vmloom does not claim success it has not confirmed.
- **Explained problems.** Health checks (missing files, abnormal state, locks, disk space, forgotten snapshots, vanished VMs) with evidence and confidence, and 26 known hypervisor errors explained in plain language (`VML-E001` … `VML-E026`).
- **Bilingual.** The command line and messages work in English and French. MCP tool names stay in English: they are the stable contract with the AI.
- **Verified on real machines.** `vmloom validate --live` checks vmloom against real hypervisors using a throwaway VM and produces anonymized reports.

## v0.1.1 support status

vmloom is an **early release**: the interface may still change before 1.0. The v0.1.1 release carries forward the support scope established in v0.1.0: only the first two providers below are supported. The experimental adapters are listed for transparency, not as a promise of production readiness.

| Hypervisor | Tool | v0.1.1 status |
|---|---|---|
| VirtualBox | `VBoxManage` | **Supported and verified** on Windows 11: full lifecycle, including the *aborted* state |
| VMware Workstation / Player | `vmrun` | **Supported**; Workstation verified on Windows 11, Player not validated separately. Limits: `vmrun` cannot report *paused* or confirm a snapshot restore |
| libvirt / QEMU | `virsh` | Experimental; partly verified on Linux, live validation not run |
| Hyper-V | PowerShell | Experimental; partly verified on Windows 11 Pro, live validation not run |
| Proxmox VE | REST API (token) | Experimental; not verified against a real server |

## Install

Requires Python 3.12+. For the supported v0.1.1 experience (same scope as v0.1.0), use VirtualBox or VMware Workstation/Player.

```bash
pip install vmloom
vmloom init       # detects hypervisors, picks visible VMs, sets the ceiling, runs a self-test
vmloom doctor     # checks the installation
```

To run vmloom without installing it persistently (requires `uv`):

```bash
uvx vmloom init
uvx vmloom doctor
```

For an MCP client configured to launch via `uvx`, use the manual configuration in [`docs/clients.md`](docs/clients.md) rather than pasting an interpreter path printed by `uvx vmloom init`.

> On Windows machines with application control (Smart App Control), the unsigned `vmloom.exe` launcher can be blocked. Use `python -m vmloom …` instead.

## Quick start

```bash
python -m vmloom list --provider virtualbox   # select a supported provider explicitly
python -m vmloom info "virtualbox:My VM"
python -m vmloom start "virtualbox:My VM" --dry-run  # shows the exact command, runs nothing
python -m vmloom health
python -m vmloom client add --target vscode    # connects your AI tool (see docs/clients.md)
```

If you chose `uvx`, prefix CLI commands with `uvx vmloom` (for example, `uvx vmloom list --provider virtualbox`). For client integration, use the `uvx` configuration in [`docs/clients.md`](docs/clients.md), rather than running `client add` through `uvx`.

Then ask your assistant: *“List my VMs and tell me which ones look unhealthy.”*

## Connect an AI tool

One command writes the MCP entry without touching the rest of the file (a timestamped backup is kept):

| Tool | Command |
|---|---|
| VS Code / Copilot | `vmloom client add --target vscode` |
| Claude Code | `vmloom client add --target portable`, or `claude mcp add` |
| Claude Desktop | `vmloom client add --target claude-desktop` |
| Cursor | `vmloom client add --target cursor` |
| Gemini CLI | `vmloom client add --target gemini` |
| Codex | `vmloom client add --target codex` |

Details, scopes and caveats: [`docs/clients.md`](docs/clients.md).

## Development

To work from a clone:

```bash
git clone https://github.com/fkmott/vmloom.git
cd vmloom
python -m pip install -e ".[dev]"
python -m pytest -q
```

## Permissions at a glance

| Mode | Allowed |
|---|---|
| `read` (default) | list, inspect, read snapshots, health, logs |
| `exec` | + start, graceful stop, pause/resume, snapshots; forced stop with `force` |
| `full` | + destructive operations (snapshot restore/delete, typed confirmation required) |

`mode:` in the configuration is a **ceiling**. `VMLOOM_MODE` and `--mode` can only lower it. Full model and honest limits: [`SECURITY.md`](SECURITY.md).

## Documentation

- [Getting started](docs/getting-started.md)
- [Connecting AI tools](docs/clients.md)
- [Hypervisors and their requirements](docs/hypervisors.md)
- [Code Mode](docs/code-mode.md)
- [Validating vmloom on your machines](docs/validation.md) — real-machine validation for v0.1.0 covered VirtualBox and VMware
- [Security model](SECURITY.md) · [Roadmap](ROADMAP.md) · [Contributing](CONTRIBUTING.md)

## License

Apache License 2.0 — see [`LICENSE`](LICENSE) and [`NOTICE`](NOTICE).
