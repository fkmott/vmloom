# Changelog

Format based on [Keep a Changelog](https://keepachangelog.com/). Versions follow [Semantic Versioning](https://semver.org/) once 1.0 is reached; before that, minor versions may change the interface.

## [0.2.0] — 2026-12-18

Supervised VM lab workflow, validated on real machines.

### Added
- Typed, allow-listed operations inside Linux guests over SSH: service status, start, stop, restart and enable; package installation with a preview first.
- Guest probes for client-VM checks limited to lab addresses unless explicitly configured.
- Multi-VM change plans, including guest operations, applied only after a human approves the plan identifier outside the AI.

### Fixed
- Health checks and the audit log now round timestamps consistently, so actions in the same millisecond cannot be missed.

### Validated on real machines
- Windows 11 with VirtualBox and VMware Workstation, and Debian 13 guests: 336 automated tests passed (5 skipped); `validate --live` passed 31 checks on VirtualBox and 27 on VMware; a two-VM Debian lab passed 24/24 checks on each hypervisor, including an approved multi-VM plan.

### Known limits
- VMware cannot read back state after pause, resume and snapshot restore; vmloom reports those operations as `completed_unverified` rather than claiming success.
- The aborted state on VirtualBox was not demonstrated in this validation run.
- Only VirtualBox and VMware Workstation are supported; libvirt, Hyper-V and Proxmox remain experimental. Linux guests only.

## [0.1.1] — 2026-12-13

Documentation and metadata: pip/uvx installation, MCP registry metadata, continuous integration. No functional changes.

## [0.1.0] — 2026-12-12

First public release.

### Added
- MCP server with **Code Mode** (`search`, `get_schema`, `execute`) over 26 typed tools, and a bilingual (English/French) command line with `--json` output and documented exit codes.
- Supported providers in v0.1.0: VirtualBox and VMware Workstation/Player (`vmrun`). Real-machine validation used VirtualBox and VMware Workstation; VMware Player was not validated separately. Experimental adapters, outside this release's support guarantee: libvirt/QEMU (`virsh`), Hyper-V (PowerShell), and Proxmox VE (REST API).
- Permissions (`read` < `exec` < `full`) with a ceiling only a human can raise, system policy, per-VM allow-lists and ceilings, change-rate limit, audit log, dry-run.
- Verified results (`verified` / `completed_unverified` / `planned`); health checks, bounded VM logs, 26 explained errors (`VML-E001`–`E026`).
- Snapshots: take, restore, delete (restore/delete need `full` and a typed confirmation).
- Change plans approved by a human; read-only guest inspection over SSH.
- `vmloom client add/remove` for VS Code, Claude Code (`.mcp.json`), Claude Desktop, Cursor, Gemini CLI and Codex; VS Code skills.

### Fixed (from real-machine runs)
- VMware: `.vmxf` and `.vmx.lck` files were mistaken for VMs; a missing `vmrun` produced a false error; saved state is detected from any `.vmss` file; guest IP without VMware Tools now reports “no IP” instead of failing.
- Hyper-V: feature detection on Windows Server (`Get-WindowsFeature`).
- `validate --live`: cleanup always runs to the end; VirtualBox 7 VM process (`VirtualBoxVM.exe`) is targeted for the *aborted* test.
- `vmloom doctor` no longer reports a missing configuration file as a problem on first run.

### Known limits
Only VirtualBox and VMware are supported in v0.1.0. See [`ROADMAP.md`](ROADMAP.md) and [`docs/hypervisors.md`](docs/hypervisors.md) for experimental adapters and known limits.
