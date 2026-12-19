# Roadmap

vmloom is for anyone running VMs, not for one particular lab. Design rules:

1. **No lab assumptions**: names, IPs, accounts, services, hypervisors and OS are discovered or declared, never hard-coded.
2. **Detect before acting**: each feature checks its prerequisites and explains how to enable them when unavailable.
3. **Never claim success without proof**: `verified` / `completed_unverified` / `planned`.
4. **Code Mode is the glue**: intelligence lives in typed, tested tools; the AI's script orchestrates.
5. **A human stays in control**: permission ceiling, approval outside the AI, typed confirmation for destructive actions.
6. **Extensible**: one hypervisor = one adapter; one failure mode = one rule.

## Releases

| Version | Content | State |
|---|---|---|
| **0.1.1** | Documentation, registry metadata and CI update. No functional changes; the v0.1.0 provider support scope is unchanged. | released |
| **0.2.0** | Supervised VM lab workflow: typed guest operations over SSH, guest probes and human-approved multi-VM plans; validated on VirtualBox and VMware Workstation with Debian 13 guests. | released |
| **1.0** | Stability promise: frozen MCP tool names, `--json` formats and exit codes; VirtualBox, VMware and libvirt verified as complete and usable by `validate --live` | planned |

The 0.x series does **not** promise a frozen contract: names or formats may still change before 1.0.

## Supported and verified

| Hypervisor | `validate --live` |
|---|---|
| VirtualBox (Windows 11) | v0.2.0: 31 checks passed; 0 failed |
| VMware Workstation (Windows 11) | v0.2.0: 27 checks passed; 0 failed |

## Experimental adapters

These adapters are present in the codebase but are not covered by the current support guarantee.

| Hypervisor | Observed validation |
|---|---|
| libvirt 12.6 (Linux) | `validate --live` not yet run |
| Hyper-V (Windows 11 Pro) | State changes and checkpoints partly verified; `validate --live` not yet run; Windows Server untested |
| Proxmox VE | Not verified against a real server |

## Remaining gaps

- `validate --live` on libvirt/QEMU, Hyper-V and Proxmox VE.
- Guest IP of a running VM with guest additions / VMware Tools.
- The *aborted* state on VMware (cannot be induced safely).
- Windows Server guest management and real-host validation for experimental providers.
- The MCP client entries for Gemini CLI and Codex inside the applications themselves.

## Later

ESXi/vSphere, XCP-ng, UTM/Parallels, WSL2, Multipass, Vagrant/Ansible connectors, a community module registry, a local web dashboard, authenticated remote transport, multi-host support, and agent evaluation suites. Arbitrary shell execution inside a guest remains out of scope; guest changes must use typed, allow-listed operations with explicit authorization and verification.
