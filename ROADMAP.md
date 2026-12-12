# Roadmap

vmloom is for **anyone** running VMs, not for one particular lab. Design rules:

1. **No lab assumptions**: names, IPs, accounts, services, hypervisors and OS are discovered or declared, never hard-coded.
2. **Detect before acting**: each feature checks its prerequisites and answers “not supported — here is how to enable it” instead of failing.
3. **Never claim success without proof**: `verified` / `completed_unverified` / `planned`.
4. **Code Mode is the glue**: intelligence lives in typed, tested tools; the AI's script orchestrates.
5. **A human stays in control**: permission ceiling, approval outside the AI, typed confirmation for destructive actions.
6. **Extensible**: one hypervisor = one adapter; one failure mode = one rule.
7. **No unsigned binary on a target PC**: the collection kit uses only system shells and the vendors' signed tools.

## Releases

| Version | Content | State |
|---|---|---|
| **0.1.0** | First public pre-release (Apache-2.0): supported providers are VirtualBox and VMware; Code Mode, permissions and audit, verified results, health and error explanations, change plans, guest inspection over SSH, MCP client setup, collection kit, `validate --live`. Other provider adapters are experimental and outside the support guarantee. | release candidate |
| 0.2 → 0.x | Promote libvirt/QEMU and Hyper-V after live validation; verify guest IP with Tools/agents; verify Proxmox against a real server; `doctor --json`; Windows Server | planned |
| **1.0** | Stability promise: frozen contract (MCP tool names, `--json` formats, exit codes, collection format) and VirtualBox + VMware + libvirt verified “complete and usable” by `validate --live` | planned |

0.1.0 does **not** promise a frozen contract: names or formats may still change before 1.0.

## Supported and verified in 0.1.0

“Scenario” = the vendors' raw commands run on a throwaway VM and compared with expectations. “`validate --live`” = vmloom's own functions driving a throwaway VM. All on real hardware.

| Hypervisor | Scenario | `validate --live` |
|---|---|---|
| VirtualBox (Windows 11) | all steps | full lifecycle, safety refusals, **aborted** state |
| VMware Workstation (Windows 11) | all steps; *paused* not observable (`vmrun` limit) | full lifecycle, safety refusals |

## Experimental adapters (not supported in 0.1.0)

These adapters are present in the codebase but have no v0.1.0 compatibility guarantee.

| Hypervisor | Observed validation |
|---|---|
| libvirt 12.6 (Linux) | Scenario steps tested; `validate --live` not yet run |
| Hyper-V (Windows 11 Pro) | State changes and checkpoints partly verified; `validate --live` not yet run; Windows Server untested |
| Proxmox VE | Not verified against a real server |

## Remaining gaps

- `validate --live` on libvirt and Hyper-V.
- Guest IP of a running VM with guest additions / VMware Tools (the test VMs had no guest OS running).
- The *aborted* state on VMware (cannot be induced safely).
- Proxmox VE against a real server; Windows Server.
- The MCP client entries for Gemini CLI and Codex inside the applications themselves (formats follow their documentation and are covered by file-level tests).
- The PowerShell and .bat collectors run only on the Windows PCs where they were tried; the `sh` collector runs in CI with stateful fake tools and on one real libvirt host.

## Later

ESXi/vSphere, XCP-ng, UTM/Parallels, WSL2, Multipass, Vagrant/Ansible connectors, a community module registry, a local web dashboard, authenticated remote transport, multi-host support, agent evaluation suites (refusals respected, no unverified success announced, approval never bypassed). Modifying the inside of a VM is deliberately out of scope.
