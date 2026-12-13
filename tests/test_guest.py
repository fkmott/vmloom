import asyncio, json
from pathlib import Path
import pytest

from conftest import VBOX_ONLY, make_service
from vmloom.errors import ExecError, NotSupportedError, StateError, VmloomError
from vmloom.executor import Result
from vmloom.guest import SshChannel, SshTarget, is_lab_target, parse_inspect, prepare_instructions, usable_ipv4, INSPECT

OUT = """### os
Debian GNU/Linux 12 (bookworm)
### kernel
6.1.0-18-amd64
### hostname
srv1
### uptime
up 3 hours
### addr
[{"ifname":"lo","operstate":"UNKNOWN","addr_info":[{"family":"inet","local":"127.0.0.1","prefixlen":8}]},
 {"ifname":"enp0s3","operstate":"UP","addr_info":[{"family":"inet","local":"172.16.0.5","prefixlen":16},{"family":"inet6","local":"fe80::1","prefixlen":64}]}]
### route
[{"dst":"default","gateway":"172.16.0.1","dev":"enp0s3"},{"dst":"172.16.0.0/16","dev":"enp0s3"}]
### dns
nameserver 172.16.0.5
search lab.lan
### disk
Filesystem 1024-blocks Used Available Capacity Mounted on
/dev/sda1 20511312 4312000 15146000 23% /
### mem
              total        used        free
Mem:           1987         512        1200
### failed
ssh.service loaded failed failed OpenBSD Secure Shell server
### listen
LISTEN 0 128 0.0.0.0:22 0.0.0.0:*
LISTEN 0 4096 172.16.0.5:53 0.0.0.0:*
### netmgr
networkctl
"""


class FakeHost:
    """Fake VirtualBox hypervisor and fake SSH in the same executor."""

    def __init__(self, ssh_out=OUT, ssh_error=None, ips="Name: /VirtualBox/GuestInfo/Net/0/V4/IP, value: 172.16.0.5, timestamp: 1, flags:"):
        self.calls, self.ssh_out, self.ssh_error, self.ips = [], ssh_out, ssh_error, ips

    async def run(self, cmd):
        self.calls.append(cmd)
        executable = Path(cmd.bin).stem.lower()
        if executable == "ssh":
            if self.ssh_error:
                raise ExecError("exec_failed", code=255, detail=self.ssh_error)
            return Result(self.ssh_out)
        if executable == "ssh-keygen":
            key = Path(cmd.args[cmd.args.index("-f") + 1])
            key.write_text("PRIVATE"), Path(str(key) + ".pub").write_text("ssh-ed25519 AAAAFAKE vmloom")
            return Result("")
        a = cmd.args
        if a == ("list", "vms"):
            return Result('"srv" {11111111-2222-3333-4444-555555555555}')
        if a[0] == "showvminfo":
            return Result('VMState="running"\nostype="Debian_64"\nmemory=1024\ncpus=1\n')
        if a[0] == "guestproperty":
            return Result(self.ips)
        return Result("")

    def ssh_calls(self):
        return [c for c in self.calls if Path(c.bin).stem.lower() == "ssh"]


def svc(host, tmp_path, key=True, mode="read", **kw):
    s = make_service(host, mode, **kw)
    s.cfg.path = tmp_path / "config.yaml"
    if key:
        (tmp_path / "keys").mkdir(exist_ok=True)
        (tmp_path / "keys" / "id_ed25519").write_text("k")
    return s


def run(c):
    return asyncio.run(c)


@pytest.fixture(autouse=True)
def _ssh_present(monkeypatch):
    monkeypatch.setattr(SshChannel, "available", lambda self: True)


def test_parse_inspect_extracts_structured_facts():
    d = parse_inspect(OUT)
    assert d["os"].startswith("Debian") and d["hostname"] == "srv1"
    assert d["interfaces"] == [{"interface": "enp0s3", "state": "UP", "ipv4": ["172.16.0.5/16"]}]
    assert d["gateway"] == "172.16.0.1" and d["dns"] == ["172.16.0.5"]
    assert d["failed_units"] == ["ssh.service"] and d["listening"] == ["0.0.0.0:22", "172.16.0.5:53"]
    assert d["memory_mb"] == {"total": 1987, "used": 512} and d["network_managers"] == ["networkctl"]
    assert d["disks"][0]["mount"] == "/" and d["disks"][0]["use"] == "23%"


def test_usable_ipv4_filters_noise():
    assert usable_ipv4(["127.0.0.1", "169.254.1.1", "10.0.2.15", "fe80::1", "10.0.2.15", "bad"]) == ["10.0.2.15"]


def test_guest_ip_from_virtualbox_guest_properties(tmp_path):
    assert run(svc(FakeHost(), tmp_path).guest_ip("srv"))["ips"] == ["172.16.0.5"]
    assert run(svc(FakeHost(ips=""), tmp_path).guest_ip("srv"))["hint"]


def test_inspect_runs_one_fixed_command_with_safe_ssh_options(tmp_path):
    h = FakeHost()
    res = run(svc(h, tmp_path).guest_inspect("srv"))
    assert res["target"] == {"host": "172.16.0.5", "user": "vmloom", "port": 22} and res["guest"]["gateway"] == "172.16.0.1"
    (c,) = h.ssh_calls()
    assert c.args[-1] == INSPECT                                    # Fixed command; no caller-supplied command text.
    a = " ".join(c.args)
    for must in ("BatchMode=yes", "PasswordAuthentication=no", "IdentitiesOnly=yes", "StrictHostKeyChecking=accept-new",
                 "known_hosts", "vmloom@172.16.0.5"):
        assert must in a
    assert c.mutating is False


def test_ssh_target_injection_is_refused(tmp_path):
    h = FakeHost()
    s = svc(h, tmp_path)
    for host in ("-oProxyCommand=evil", "a b", "x;rm -rf /", "$(id)", "10.0.0.1\nnext", " "):
        with pytest.raises(VmloomError):
            run(s.guest_inspect("srv", host=host))
    with pytest.raises(VmloomError):
        run(s.guest_inspect("srv", user="root; id"))
    with pytest.raises(VmloomError):
        run(s.guest_inspect("srv", port=70000))
    assert h.ssh_calls() == []


def test_missing_key_gives_actionable_error_and_no_ssh_call(tmp_path):
    h = FakeHost()
    with pytest.raises(VmloomError) as e:
        run(svc(h, tmp_path, key=False).guest_inspect("srv"))
    assert "guest prepare" in str(e.value) and h.ssh_calls() == []


def test_vm_must_be_running(tmp_path):
    class Off(FakeHost):
        async def run(self, cmd):
            if cmd.args and cmd.args[0] == "showvminfo":
                return Result('VMState="poweroff"\n')
            return await super().run(cmd)
    with pytest.raises(StateError):
        run(svc(Off(), tmp_path).guest_inspect("srv"))


def test_ssh_errors_are_diagnosed(tmp_path):
    for msg, code in (("Permission denied (publickey).", "VML-E025"), ("ssh: connect to host 1.2.3.4 port 22: Connection refused", "VML-E026"),
                      ("WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED!", "VML-E024")):
        with pytest.raises(ExecError) as e:
            run(svc(FakeHost(ssh_error=msg), tmp_path).guest_inspect("srv"))
        assert code in str(e.value)


def test_probes_are_validated_and_lab_only(tmp_path):
    h = FakeHost(ssh_out="OK")
    s = svc(h, tmp_path, mode="exec")
    assert run(s.guest_probe("srv", "tcp", "172.16.0.5", 53))["ok"] is True
    assert run(s.guest_probe("srv", "ping", "gateway"))["ok"] is True
    for bad in ("1.2.3.4;id", "$(id)", "-x", "a|b", "a b", "`id`"):
        with pytest.raises(VmloomError):
            run(s.guest_probe("srv", "ping", bad))
    with pytest.raises(VmloomError):
        run(s.guest_probe("srv", "tcp", "8.8.8.8", 53))                 # Public IP rejected.
    with pytest.raises(VmloomError):
        run(s.guest_probe("srv", "tcp", "example.com", 443))            # Public hostname rejected.
    with pytest.raises(VmloomError):
        run(s.guest_probe("srv", "tcp", "10.0.0.1", 99999))
    with pytest.raises(VmloomError):
        run(s.guest_probe("srv", "nmap", "10.0.0.1"))
    s.cfg.guest = {"allow_public_probes": True}
    assert run(s.guest_probe("srv", "tcp", "8.8.8.8", 53))["ok"]         # autorisation explicite


def test_probe_needs_exec_level_and_is_not_rate_limited_as_a_change(tmp_path):
    from vmloom.errors import PolicyError
    with pytest.raises(PolicyError):
        run(svc(FakeHost(ssh_out="OK"), tmp_path, mode="read").guest_probe("srv", "ping", "gw"))
    s = svc(FakeHost(ssh_out="OK"), tmp_path, mode="exec", max_mutations_per_minute=1)
    for _ in range(5):
        assert run(s.guest_probe("srv", "ping", "gw"))["ok"]


def test_helpers_lab_targets():
    assert all(is_lab_target(x) for x in ("10.0.0.1", "192.168.1.1", "172.16.0.5", "127.0.0.1", "srv", "dc1.lab.lan", "x.local"))
    assert not any(is_lab_target(x) for x in ("8.8.8.8", "example.com", "1.1.1.1"))


def test_prepare_creates_key_only_when_a_human_asks(tmp_path):
    h = FakeHost()
    s = svc(h, tmp_path, key=False)
    with pytest.raises(VmloomError):
        run(s.guest_prepare("srv", create_key=False))                   # AI never creates credentials.
    res = run(s.guest_prepare("srv", create_key=True))
    assert res["key_created"] is True and res["public_key"].startswith("ssh-ed25519") and res["detected_ips"] == ["172.16.0.5"]
    joined = "\n".join(res["steps"]["debian_ubuntu"])
    assert "no-port-forwarding" in joined and "sudo useradd" in joined and "NOPASSWD" not in joined and "sudoers" not in joined
    assert "PRIVATE" not in json.dumps(res)                              # The private key is never returned.


def test_ip_discovery_for_every_hypervisor_output_format():
    from vmloom.providers.libvirt import LibvirtProvider
    from vmloom.providers.hyperv import HyperVProvider
    from vmloom.providers.vmware import VMwareProvider
    virsh_out = (" Name       MAC address          Protocol     Address\n" + "-" * 70 +
                 "\n vnet0      52:54:00:aa:bb:cc    ipv4         192.168.122.50/24\n")

    class V:
        async def run(self, cmd):
            if "domstate" in cmd.args or "dominfo" in cmd.args:
                return Result("State: running\nUUID: x\nName: d\n")
            return Result(virsh_out)
    assert run(LibvirtProvider(V(), {"uri": "test:///default"}).guest_ips("d")) == ["192.168.122.50"]

    class H:
        async def run(self, cmd):
            op = cmd.args[-1].split("# vmloom:")[1].split("\n")[0]
            if op == "list":
                return Result('[{"Id":"1","Name":"d","State":"Running"}]')
            return Result('["192.168.0.5","fe80::1"]')
    assert run(HyperVProvider(H()).guest_ips("d")) == ["192.168.0.5"]            # IPv6 was already filtered out.
    assert usable_ipv4(["192.168.0.5", "fe80::1"]) == ["192.168.0.5"]


def test_virtualbox_7_2_guestproperty_format_and_stale_ips_of_a_saved_vm(tmp_path):
    """Regression test for VirtualBox 7.2.22 output: "= 'ip' @ date" format and stale IPs from a saved VM."""
    from vmloom.providers.virtualbox import parse_guest_ips
    real = ("/VirtualBox/GuestInfo/Net/0/V4/IP = '192.168.56.101' @ 2026-12-05T20:30:01.221Z TRANSIENT, TRANSRESET\n"
            "/VirtualBox/GuestInfo/Net/1/V4/IP = '10.0.2.15'   @ 2026-12-05T20:30:01.233Z TRANSIENT, TRANSRESET\n")
    assert parse_guest_ips(real) == ["192.168.56.101", "10.0.2.15"]
    assert parse_guest_ips("No properties found.") == []
    assert run(svc(FakeHost(ips=real), tmp_path).guest_ip("srv"))["ips"] == ["192.168.56.101", "10.0.2.15"]

    class Saved(FakeHost):
        async def run(self, cmd):
            if cmd.args and cmd.args[0] == "showvminfo":
                self.calls.append(cmd)
                return Result('VMState="saved"\nostype="Debian_64"\nmemory=1024\ncpus=1\n')
            return await super().run(cmd)
    r = run(svc(Saved(ips=real), tmp_path).guest_ip("srv"))
    assert r["ips"] == [] and "saved" in r["hint"]
