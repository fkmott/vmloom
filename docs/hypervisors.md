# Hypervisors

In **v0.2.0, VirtualBox and VMware Workstation are the supported providers**. Real-machine validation was performed for v0.2.0 with VirtualBox and VMware Workstation and Debian 13 guests. The VMware adapter's `validated` status is selected by `providers.vmware.type`; Player and Fusion are not covered by the support guarantee. The other adapters are experimental: they may work, but are not covered by the v0.2.0 compatibility or support guarantee.

| Hypervisor | v0.2.0 status | Needs | Configuration |
|---|---|---|---|
| VirtualBox | Supported and verified | `VBoxManage` installed | none |
| VMware Workstation | Supported and verified | `vmrun`; VMs under `Documents\Virtual Machines` | `providers.vmware.type: ws` and `providers.vmware.vm_dirs` |
| VMware Player / Fusion | Experimental adapter variants; not independently validated | `vmrun` | `providers.vmware.type: player` or `fusion` |
| libvirt / QEMU | Experimental; `validate --live` not run on a real QEMU/KVM host | `virsh` on Linux, libvirt permissions | `providers.libvirt.uri` (`qemu:///session` works without root) |
| Hyper-V | Experimental; partial development checks only, `validate --live` not run | Windows Pro or Server, an administrator or “Hyper-V Administrators” account | none (the Windows feature must be enabled) |
| Proxmox VE | Experimental; not verified against a real server | An API token (roles `PVEVMUser` + `PVEAuditor`) | see below |

vmloom only ever runs the **vendor's own tool** (or its HTTPS API); there is no bundled binary. Providers *build* commands; a single executor runs, simulates (dry-run), records or replays them, which is what makes dry-run, auditing and offline testing possible.

## Known limits

- **VirtualBox**: a snapshot can only be taken while the VM is powered off (vmloom enforces this). Graceful stop depends on the guest honouring the ACPI request.
- **VMware**: `vmrun list` shows running VMs only, so vmloom scans the configured folders for `.vmx` files. `vmrun` cannot tell *paused* from *running*, and the result of a snapshot restore cannot be read back from outside. Guest IP and graceful stop need VMware Tools; without them vmloom reports “no IP” rather than failing.
- **libvirt**: after `snapshot-revert` a VM can come back running; check the state afterwards.
- **Hyper-V**: the VM name is passed through an environment variable, never inside the script, and must exist in the real VM list.
- **Proxmox**: the token secret comes from an environment variable only (never the configuration, logs or recordings); only whitelisted routes and fields are sent; TLS is verified (pin the SHA-256 fingerprint or `ca_file` for self-signed certificates).

## Proxmox configuration

```yaml
providers:
  proxmox:
    url: https://pve.lan:8006
    token_id: root@pam!vmloom
    token_env: VMLOOM_PROXMOX_TOKEN        # export VMLOOM_PROXMOX_TOKEN=<secret>
    fingerprint: "AA:BB:..."               # SHA-256 fingerprint of the certificate
```

## Inside the VMs (optional, SSH)

`vmloom guest prepare "VM"` then `vmloom guest check "VM"` inspect a **Linux** VM over SSH: key-only authentication, a private `known_hosts`, and fixed commands (the caller never supplies text executed in the guest). `guest_inspect` reports interface IPv4 and IPv6 addresses. `guest_services` lists systemd services; `guest_service_status` reads a service explicitly listed in the host config.

Service changes and package installation are typed plan steps and require a human to approve the plan. Start/stop/restart require `exec`; persistent enable/disable and apt package installation require `full`. Package plans include an apt simulation, which is sealed into the approval and must still match at apply time. To enable them, add explicit per-VM allowlists:

```yaml
guest:
  vms:
    "web-*":
      services: [nginx.service, ssh.service]
      packages: [nginx, curl]
```

`vmloom guest prepare "VM"` prints the exact limited `sudoers` rule for the listed services and packages. An administrator must install and validate that rule inside the guest; vmloom never writes it. Only exact `systemctl` actions and `apt-get install` commands for listed entries are granted, without a general shell or sudo access.

The `guest_probe` tool (exec level) tests services *from* a client VM (DNS / TCP / HTTP / ping). Targets are limited to lab addresses and local names unless `guest.allow_public_probes: true` is explicitly configured.
