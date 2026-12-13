# Validating vmloom on real machines

*[Version française](fr/validation.md)*

Unit tests cannot confirm how a hypervisor behaves on your machine. `validate` runs read-only checks against configured providers and saves an anonymized report. The optional `--live` mode also creates a small temporary VM and exercises vmloom's operations against it.

The supported scope in **v0.1.1** remains **VirtualBox and VMware Workstation/Player**, carried forward from v0.1.0. Real-machine validation was performed for v0.1.0 with VirtualBox and VMware Workstation; VMware Player was not validated separately. Other providers remain experimental and do not expand the v0.1.1 support guarantee.

## Read-only checks

```bash
python -m vmloom validate
python -m vmloom validate --provider virtualbox
```

The command lists configured VMs, checks their information and snapshots, runs health checks, and previews supported actions without changing VM state. Reports are written to `vmloom-rapports/valider-<date>/reports/` with an accompanying `report.zip`.

To check a specific installed VM with an optional active trial, use `--vm`. The operation requires confirmation and leaves its safety snapshot in place:

```bash
python -m vmloom validate --vm "My VM"
```

## Live checks

```bash
python -m vmloom validate --live --provider virtualbox
python -m vmloom validate --live --provider vmware
```

Run one command at a time on your own test machine. After confirmation, vmloom creates a small temporary VM with the selected provider's tool and tests list, info, health, logs, snapshots, start, pause/resume, save, restart from saved, power off, guest IP, and safety refusals. It removes the temporary VM at the end. On VirtualBox, the run also tests recovery after the VM process stops unexpectedly. Unsupported observations are reported as warnings rather than failures.

The report contains anonymized results only: no raw command output, VM-name mapping, or audit log. Check that no `vmloom-live-…` VM remains in your hypervisor after a run; if one does, remove it manually.
