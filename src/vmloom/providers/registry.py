"""Registre des providers. Ajouter un hyperviseur = une classe + une ligne ici."""
from .base import Provider
from .virtualbox import VirtualBoxProvider
from .hyperv import HyperVProvider
from .libvirt import LibvirtProvider
from .proxmox import ProxmoxProvider
from .vmware import VMwareProvider

PROVIDERS: dict[str, type] = {
    "virtualbox": VirtualBoxProvider,
    "vmware": VMwareProvider,
    "libvirt": LibvirtProvider,
    "hyperv": HyperVProvider,
    "proxmox": ProxmoxProvider,
}
