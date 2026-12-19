# MCP registry listing

Use this metadata when preparing a vmloom listing.

- **Name:** vmloom
- **Description:** An MCP server for controlled VM operations with three meta-tools and a human-controlled permission ceiling; v0.2.0 supports VirtualBox and VMware, while other adapters remain experimental.
- **Command:** `uvx vmloom serve` (requires `uv`; no persistent vmloom installation)
- **Repository:** https://github.com/fkmott/vmloom
- **License:** Apache-2.0
- **Platforms:** Python 3.12+; host compatibility depends on the hypervisor. Real-machine validation for v0.2.0 covered Windows 11 with VirtualBox and VMware Workstation. VMware Player and Fusion variants are not independently validated; libvirt/QEMU, Hyper-V and Proxmox adapters remain experimental in v0.2.0.
