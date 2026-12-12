# Changelog

Format based on [Keep a Changelog](https://keepachangelog.com/). Versions follow [Semantic Versioning](https://semver.org/) once 1.0 is reached; before that, minor versions may change the interface.

## [0.1.0] — unreleased

First public release.

### Added
- MCP server with **Code Mode** (`search`, `get_schema`, `execute`) over 26 typed tools, and a bilingual (English/French) command line with `--json` output and documented exit codes.
- Supported providers in v0.1.0: VirtualBox and VMware Workstation/Player (`vmrun`). Experimental adapters, outside this release's support guarantee: libvirt/QEMU (`virsh`), Hyper-V (PowerShell), and Proxmox VE (REST API).
- Permissions (`read` < `exec` < `full`) with a ceiling only a human can raise, system policy, per-VM allow-lists and ceilings, change-rate limit, audit log, dry-run.
- Verified results (`verified` / `completed_unverified` / `planned`); health checks, bounded VM logs, 26 explained errors (`VML-E001`–`E026`).
- Snapshots: take, restore, delete (restore/delete need `full` and a typed confirmation).
- Change plans approved by a human; read-only guest inspection over SSH.
- `vmloom client add/remove` for VS Code, Claude Code (`.mcp.json`), Claude Desktop, Cursor, Gemini CLI and Codex; VS Code skills.
- Collection kit (read-only sh / PowerShell / .bat scripts), scenario on a throwaway VM, batch import into one anonymized archive, and `vmloom validate --live`.

### Fixed (from real-machine runs)
- VMware: `.vmxf` and `.vmx.lck` files were mistaken for VMs; a missing `vmrun` produced a false error; saved state is detected from any `.vmss` file; guest IP without VMware Tools now reports “no IP” instead of failing.
- Hyper-V: feature detection on Windows Server (`Get-WindowsFeature`).
- Collection scripts: `Split-Path -LiteralPath … -Parent` is invalid in Windows PowerShell 5.1 and broke reading `.vmx` files.
- `validate --live`: cleanup always runs to the end; VirtualBox 7 VM process (`VirtualBoxVM.exe`) is targeted for the *aborted* test.
- `vmloom doctor` no longer reports a missing configuration file as a problem on first run.

### Known limits
Only VirtualBox and VMware are supported in v0.1.0. See [`ROADMAP.md`](ROADMAP.md) and [`docs/hypervisors.md`](docs/hypervisors.md) for experimental adapters and known limits.
