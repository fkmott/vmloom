# Validating vmloom on real machines

*[Version française](fr/validation.md)*

Unit tests cannot tell whether a hypervisor behaves as vmloom expects, so vmloom ships two ways to check it on real machines and to turn what it sees into regression tests. Both are **opt-in**, run only on a machine whose owner agreed, and produce **anonymized** reports.

For the supported **v0.1.0** release, the validation scope is **VirtualBox and VMware Workstation/Player only**. Other providers are experimental; testing them is optional and does not expand the v0.1.0 support guarantee.

| | Collection kit | `vmloom validate --live` |
|---|---|---|
| Needs Python | no (sh, PowerShell or .bat only) | yes (vmloom installed) |
| What it runs | the vendors' read-only commands, then a scenario on a throwaway VM | vmloom's own functions on a throwaway VM |
| Answers | “what does this hypervisor really output?” | “does vmloom do the right thing with it?” |
| Use on | any PC, including other people's | your own test machines |

Both touch **only** a throwaway VM they create themselves (`vmloom-scn-…` or `vmloom-live-…`, no disk, a few MB) and delete it at the end. No existing VM is modified.

## A. Collection kit (no Python on the target PC)

Build the kit with `python tools/build_collect_kit.py` (or `vmloom collect-scripts`). It contains only scripts: they use the system shells and the vendors' signed tools, so they work on PCs with Windows application control.

On the target PC, unzip the kit, then:

- **Windows**: right-click `tout.bat` → *Run as administrator* (needed for Hyper-V).
- **Linux/macOS**: `sudo sh tout.sh`.

`tout` runs the read-only collection, then the scenario (you type `SCENARIO` once to confirm). Progress is shown step by step.

On your own machine, import everything collected:

```bash
python -m vmloom import "<kit folder>/collectes"
```

This writes, in `imports/`, one file **`envoi-<date>.zip`** (anonymized — the only file to share) and one folder **`prive-<date>/`** (alias → real-name mapping — never share). Importing is incremental: already imported collections are skipped (`--again` to redo). The import replays each recorded command through the real providers, compares expected and observed VM states for each scenario step, and lists which hypervisors and VM states are still missing.

The collection kit is general-purpose and may include experimental providers. For v0.1.0 support validation limited to VirtualBox and VMware, use the explicit `--provider` commands in section B.

## B. `vmloom validate --live`

```bash
python -m vmloom validate --live --provider virtualbox   # type ESSAI to confirm
python -m vmloom validate --live --provider vmware       # run separately for VMware
```

Run one command at a time on your own test machine. vmloom creates a throwaway VM with the selected provider's tool, then drives it with its **own** functions: list, info, health, logs, snapshot, start, pause/resume, save, restart from saved, power off, snapshot restore and delete, guest IP, plus safety refusals. On VirtualBox it also kills the throwaway VM's process to check that vmloom reports `aborted` and can restart it. If the hypervisor answers something else, that is a recorded warning, not a failure.

Use experimental providers only for optional evaluation; pass their provider explicitly and do not treat their results as v0.1.0 support evidence.

The result is `vmloom-rapports/valider-<date>/envoi.zip` (share) and a `prive` folder (keep).

To check IP detection on an installed VM, run `python -m vmloom validate --vm "My VM"` with the VM powered off (a safety snapshot is taken first).

## What is checked, what is not

- Collection and replay: every recorded command must replay with **0 misses**.
- Scenario: expected vs observed state for each step; known limits (VMware cannot report *paused*) are flagged, not counted as failures.
- PowerShell and .bat scripts are verified statically in CI and then run on real Windows PCs; the `sh` script runs in CI against stateful fake tools.

## After a run

Check that no `vmloom-scn-…` or `vmloom-live-…` VM remains in your hypervisor; if one does, delete it by hand and report it. Never publish a `prive` folder or `correspondance.json`.
