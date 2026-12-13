# MCP registry listing

Use this metadata when preparing a vmloom listing. The project owner submits it from their own account; do not submit on the owner's behalf.

- **Name:** vmloom
- **Description:** An MCP server for controlled VM operations with three meta-tools and a human-controlled permission ceiling; v0.1.0 supports VirtualBox and VMware, while other adapters remain experimental.
- **Command:** `uvx vmloom serve` (requires `uv`; no persistent vmloom installation)
- **Repository:** https://github.com/fkmott/vmloom
- **License:** Apache-2.0
- **Platforms:** Python 3.12+; host compatibility depends on the hypervisor. v0.1.0 real-machine validation covered Windows 11 with VirtualBox and VMware Workstation; VMware Player was not validated separately. libvirt/QEMU, Hyper-V and Proxmox adapters are experimental.
