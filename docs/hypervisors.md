# Hypervisors

In **v0.1.1, VirtualBox and VMware Workstation/Player remain the supported providers**, carrying forward the v0.1.0 scope. Real-machine validation was performed for v0.1.0 with VirtualBox and VMware Workstation; VMware Player was not validated separately. The other adapters are experimental: they may work, but are not covered by the v0.1.1 compatibility or support guarantee.

| Hypervisor | v0.1.1 status | Needs | Configuration |
|---|---|---|---|
| VirtualBox | Supported and verified | `VBoxManage` installed | none |
| VMware Workstation / Player | Supported; Workstation verified, Player not validated separately | `vmrun`; VMs under `Documents\Virtual Machines` | `providers.vmware.vm_dirs` if elsewhere |
| libvirt / QEMU | Experimental | `virsh` on Linux, libvirt permissions | `providers.libvirt.uri` (`qemu:///session` works without root) |
| Hyper-V | Experimental | Windows Pro or Server, an administrator or “Hyper-V Administrators” account | none (the Windows feature must be enabled) |
| Proxmox VE | Experimental | An API token (roles `PVEVMUser` + `PVEAuditor`) | see below |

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

## Inside the VMs (optional, read-only)

`vmloom guest prepare "VM"` then `vmloom guest check "VM"` inspect a **Linux** VM over SSH: key-only authentication, a private `known_hosts`, fixed commands (the caller never supplies text executed in the guest), an account without sudo. The `guest_probe` tool (exec level) tests services *from* a client VM (dns / tcp / http / ping, lab-range addresses only unless explicitly allowed). vmloom does not modify the inside of a VM.
