# Getting started

*[Version française](fr/demarrage.md)*

## 1. Install

Requires Python 3.12+ and VirtualBox or VMware Workstation. The v0.2.0 release supports VirtualBox and VMware Workstation. VMware Player and Fusion are available adapter variants but have not been independently validated and are not covered by the support guarantee. Adapters for libvirt/QEMU, Hyper-V and Proxmox VE remain experimental and are not covered by v0.2.0's support guarantee.

```bash
pip install vmloom
vmloom init       # detects hypervisors, lists your VMs, lets you pick which ones the AI sees
vmloom doctor     # confirms hypervisors and Code Mode are available
```

To run vmloom without installing it persistently (requires `uv`):

```bash
uvx vmloom init
uvx vmloom doctor
```

`init` writes the configuration, runs a self-test (MCP server and a Code Mode script) and prints the block to paste into your MCP client. Use `--yes --plain` in scripts.
It may also detect experimental adapters; their detection does not make them supported in v0.2.0. Select `virtualbox` or `vmware` explicitly when operating VMs.
If you ran `init` with `uvx`, use the `uvx` client configuration in [Connecting AI tools](clients.md) instead of pasting the interpreter path printed by `init`.

## 2. First commands (read-only, safe)

| Command | What you should see |
|---|---|
| `vmloom list --provider virtualbox` | VirtualBox VMs with their state |
| `vmloom info "virtualbox:My VM"` (or `vmware:My VM`) | memory, CPUs, network adapters, disks |
| `vmloom health [VM]` | “no problem”, or a precise list (missing file, abnormal state, lock, low disk, old snapshots) |
| `vmloom start "virtualbox:My VM" --dry-run` | the exact command, **nothing is run** |
| `vmloom guide` | the useful commands in order, safest first |

Quote VM names that contain spaces. Use `--provider virtualbox` or `--provider vmware` to stay within the supported v0.2.0 scope; prefix duplicate VM names with the provider (`virtualbox:My VM`).

## 3. Try it safely on your own VM

```bash
vmloom trial        # French: vmloom essai
```

A guided test on **one VM you choose**: it takes a safety snapshot first, then starts, pauses, resumes and stops it, asking you to type the exact VM name to confirm. Nothing is deleted. The VM ends powered off; the safety snapshot stays (delete it in your hypervisor if you do not want it).

## 4. Let an AI use it

```bash
vmloom client add --target vscode        # or portable, cursor, claude-desktop, gemini, codex
```

Run this helper after installing vmloom with pip; it records the current Python interpreter in the client config. If you use `uvx`, use the manual configuration in [Connecting AI tools](clients.md). The helper creates three MCP entries: `vmloom-read`, `vmloom-exec`, `vmloom-full`. Start with `vmloom-read`. To let the AI act, raise the ceiling yourself in a terminal:

```bash
vmloom permissions --set exec            # you type the mode again to confirm
```

See [Connecting AI tools](clients.md) and [Code Mode](code-mode.md).

## 5. Change plans: the AI proposes, you approve

For multi-step changes the AI prepares a **plan** (typed steps: snapshot, start, shutdown, wait for a state, verify…). You review and approve it in a terminal; the AI then applies it step by step.

```bash
vmloom plan show <id>
vmloom plan approve <id>        # there is no MCP tool that can approve
```

Each step goes through permissions, the change-rate limit, the audit log and state verification. The plan stops at the first failure. One approval = one execution.

## 6. Command reference

| English | Français |
|---|---|
| `vmloom list` / `info` | `lister` / `infos` |
| `vmloom start` / `stop [--force]` | `demarrer` / `arreter` |
| `vmloom pause` / `resume` / `save` | `pause` / `reprendre` / `sauver` |
| `vmloom snapshots "VM"` | `instantanes` |
| `vmloom snapshot take\|restore\|delete "VM" NAME` | `instantane …` (restore/delete: type the exact VM name) |
| `vmloom health` / `logs "VM"` / `explain VML-E014` | `sante` / `traces` / `expliquer` |
| `vmloom permissions [--set exec]` | `permissions` |
| `vmloom audit` / `doctor` / `init` / `uninstall` / `serve` | `journal` / `diagnostic` / `installer` / `desinstaller` / `serveur` |

For scripts: read commands accept `--json`. Exit codes: `0` OK · `1` problem found · `2` usage / unsupported / missing tool · `3` refused (permissions, confirmation, `--force`) · `4` not found or ambiguous · `5` VM in an incompatible state. Shell completion: `vmloom --install-completion`.

Language: `VMLOOM_LANG=fr|en`, `language:` in the configuration, or the system language.

## 7. Windows application control

If `vmloom.exe` is blocked, use `python -m vmloom …`. To keep the short command in a PowerShell session: `function vmloom { python -m vmloom @args }`.

## Development

To work from a clone:

```bash
git clone https://github.com/fkmott/vmloom.git
cd vmloom
python -m pip install -e ".[dev]"
python -m pytest -q
```
