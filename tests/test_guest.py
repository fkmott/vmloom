import asyncio, json
from pathlib import Path
import pytest

from conftest import VBOX_ONLY, make_service
from vmloom.errors import ExecError, NotSupportedError, PolicyError, StateError, VmloomError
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

    def __init__(self, ssh_out=OUT, ssh_error=None, ips="Name: /VirtualBox/GuestInfo/Net/0/V4/IP, value: 172.16.0.5, timestamp: 1, flags:",
                 service_state="active", enabled_state="disabled", ignore_service_actions=False):
        self.calls, self.ssh_out, self.ssh_error, self.ips = [], ssh_out, ssh_error, ips
        self.service_state = service_state
        self.enabled_state = enabled_state
        self.ignore_service_actions = ignore_service_actions
        self.installed_packages = set()
        self.package_preview_operations = None

    async def run(self, cmd):
        self.calls.append(cmd)
        executable = Path(cmd.bin).stem.lower()
        if executable == "ssh":
            if self.ssh_error:
                raise ExecError("exec_failed", code=255, detail=self.ssh_error)
            remote = cmd.args[-1]
            if remote.startswith("systemctl list-units"):
                return Result("nginx.service loaded active running Web server\nssh.service loaded active running OpenSSH server")
            if remote.startswith("systemctl show"):
                substate = "running" if self.service_state == "active" else "dead"
                return Result(f"loaded\n{self.service_state}\n{substate}\n{self.enabled_state}")
            if remote.startswith("sudo -n /usr/bin/systemctl"):
                if not self.ignore_service_actions:
                    action = remote.split()[-2]
                    if action == "stop":
                        self.service_state = "inactive"
                    elif action == "enable":
                        self.enabled_state = "enabled"
                    elif action == "disable":
                        self.enabled_state = "disabled"
                    else:
                        self.service_state = "active"
                return Result("")
            if remote.startswith("apt-get -s"):
                package = remote.split()[-1]
                operations = self.package_preview_operations
                if operations is None:
                    operations = [f"Inst {package} (1.0 repo)", f"Conf {package} (1.0 repo)"]
                return Result("\n".join(operations))
            if remote.startswith("dpkg-query -W"):
                package = remote.split("--", 1)[1].split()[0]
                return Result(f"installed 1.0" if package in self.installed_packages else "")
            if remote.startswith("sudo -n /usr/bin/apt-get install"):
                if not self.ignore_service_actions:
                    self.installed_packages.add(remote.split()[-1])
                return Result("")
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
    assert d["interfaces"] == [{"interface": "enp0s3", "state": "UP", "ipv4": ["172.16.0.5/16"],
                                "ipv6": ["fe80::1/64"]}]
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
    with pytest.raises(VmloomError):
        run(s.guest_inspect("srv", port=True))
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
        run(s.guest_probe("srv", "dns", "example.com"))                 # DNS lookups are lab-scoped too.
    with pytest.raises(VmloomError):
        run(s.guest_probe("srv", "tcp", "10.0.0.1", 99999))
    with pytest.raises(VmloomError):
        run(s.guest_probe("srv", "http", "gateway", 70000))
    with pytest.raises(VmloomError):
        run(s.guest_probe("srv", "nmap", "10.0.0.1"))
    s.cfg.guest = {"allow_public_probes": True}
    assert run(s.guest_probe("srv", "tcp", "8.8.8.8", 53))["ok"]         # autorisation explicite
    assert run(s.guest_probe("srv", "dns", "example.com"))["ok"]


def test_guest_service_inventory_and_status_are_fixed_and_allowlisted(tmp_path):
    h = FakeHost()
    s = svc(h, tmp_path)
    s.cfg.guest = {"vms": {"srv": {"services": ["nginx"]}}}

    inventory = run(s.guest_services("srv"))
    status = run(s.guest_service_status("srv", "nginx.service"))

    assert inventory["services"][0] == {
        "name": "nginx.service", "load_state": "loaded", "active_state": "active",
        "sub_state": "running", "description": "Web server"
    }
    assert status["service"]["active_state"] == "active"
    assert status["service"]["enabled_state"] == "disabled"
    assert all(c.args[-1].startswith("systemctl ") for c in h.ssh_calls())
    with pytest.raises(VmloomError, match="not allowlisted"):
        run(s.guest_service_status("srv", "sshd"))
    for bad in ("--help", "nginx;id", "a b", "../foo"):
        with pytest.raises(VmloomError):
            run(s.guest_service_status("srv", bad))


def test_service_plan_requires_allowlist_and_verifies_the_result(tmp_path):
    from vmloom import plans as P
    h = FakeHost(service_state="inactive")
    s = svc(h, tmp_path, mode="exec")
    with pytest.raises(VmloomError, match="not allowlisted"):
        run(s.plan_create("srv", "start unlisted service", [
            {"op": "guest_service_start", "service": "nginx"}
        ]))
    assert h.ssh_calls() == []

    s.cfg.guest = {"vms": {"srv": {"services": ["nginx"]}}}
    pid = run(s.plan_create("srv", "start nginx", [
        {"op": "guest_service_start", "service": "nginx"}
    ]))["plan_id"]
    P.approve(s._store(), pid)
    job = run(s.plan_apply(pid))

    assert job["status"] == "done"
    assert h.service_state == "active"
    assert any("sudo -n /usr/bin/systemctl start nginx.service" == c.args[-1] for c in h.ssh_calls())

    with pytest.raises(VmloomError, match="not allowlisted"):
        run(s.plan_create("srv", "install unlisted package", [
            {"op": "guest_package_install", "package": "curl"}
        ]))


def test_service_plan_stops_when_post_action_state_is_not_verified(tmp_path):
    from vmloom import plans as P
    h = FakeHost(service_state="inactive", ignore_service_actions=True)
    s = svc(h, tmp_path, mode="exec")
    s.cfg.guest = {"vms": {"srv": {"services": ["nginx"]}}}
    pid = run(s.plan_create("srv", "start nginx", [
        {"op": "guest_service_start", "service": "nginx"}
    ]))["plan_id"]
    P.approve(s._store(), pid)

    job = run(s.plan_apply(pid))

    assert job["status"] == "failed"
    assert job["steps"][0]["status"] == "failed"


def test_full_service_config_change_requires_full_mode_and_is_verified(tmp_path):
    from vmloom import plans as P
    h = FakeHost(enabled_state="disabled")
    read_service = svc(h, tmp_path, mode="read")
    read_service.cfg.guest = {"vms": {"srv": {"services": ["nginx"]}}}
    pid = run(read_service.plan_create("srv", "enable nginx", [
        {"op": "guest_service_enable", "service": "nginx"}
    ]))["plan_id"]
    P.approve(read_service._store(), pid)

    exec_service = svc(h, tmp_path, mode="exec", audit_log=tmp_path / "audit.jsonl")
    exec_service.cfg.guest = read_service.cfg.guest
    with pytest.raises(PolicyError):
        run(exec_service.plan_apply(pid))
    assert h.enabled_state == "disabled"
    assert any(event.get("tool") == "plan_apply" and event.get("level") == "full"
               and event.get("allowed") is False for event in exec_service.audit.tail())

    full_service = svc(h, tmp_path, mode="full")
    full_service.cfg.guest = read_service.cfg.guest
    assert run(full_service.plan_apply(pid))["status"] == "done"
    assert h.enabled_state == "enabled"

    disable_id = run(full_service.plan_create("srv", "disable nginx", [
        {"op": "guest_service_disable", "service": "nginx"}
    ]))["plan_id"]
    P.approve(full_service._store(), disable_id)
    assert run(full_service.plan_apply(disable_id))["status"] == "done"
    assert h.enabled_state == "disabled"


def test_package_install_plan_seals_simulation_requires_full_and_verifies(tmp_path):
    from vmloom import plans as P
    h = FakeHost()
    s = svc(h, tmp_path, mode="read")
    s.cfg.guest = {"vms": {"srv": {"packages": ["nginx"]}}}

    preview = run(s.guest_package_preview("srv", "nginx"))
    assert preview["preview"]["operations"] == ["Inst nginx (1.0 repo)", "Conf nginx (1.0 repo)"]
    pid = run(s.plan_create("srv", "install nginx", [
        {"op": "guest_package_install", "package": "nginx"}
    ]))["plan_id"]
    plan = P.approve(s._store(), pid)
    assert plan["steps"][0]["preview"]["operations"] == preview["preview"]["operations"]

    exec_service = svc(h, tmp_path, mode="exec")
    exec_service.cfg.guest = s.cfg.guest
    with pytest.raises(PolicyError):
        run(exec_service.plan_apply(pid))
    assert "nginx" not in h.installed_packages

    full_service = svc(h, tmp_path, mode="full")
    full_service.cfg.guest = s.cfg.guest
    job = run(full_service.plan_apply(pid))
    assert job["status"] == "done" and "nginx" in h.installed_packages


def test_package_preview_drift_after_approval_stops_before_install(tmp_path):
    from vmloom import plans as P
    h = FakeHost()
    s = svc(h, tmp_path, mode="full")
    s.cfg.guest = {"vms": {"srv": {"packages": ["nginx"]}}}
    pid = run(s.plan_create("srv", "install nginx", [
        {"op": "guest_package_install", "package": "nginx"}
    ]))["plan_id"]
    P.approve(s._store(), pid)
    h.package_preview_operations = ["Inst nginx (2.0 repo)"]

    job = run(s.plan_apply(pid))

    assert job["status"] == "failed"
    assert "nginx" not in h.installed_packages


def test_guest_prepare_prints_only_exact_allowlisted_sudoers_commands(tmp_path):
    h = FakeHost()
    s = svc(h, tmp_path)
    s.cfg.guest = {"vms": {"srv": {"services": ["nginx", "ssh"], "packages": ["curl"]}}}
    (tmp_path / "keys" / "id_ed25519.pub").write_text("ssh-ed25519 AAAAFAKE vmloom")

    result = run(s.guest_prepare("srv"))

    rule = result["service_access"]["sudoers_rule"]
    assert "systemctl start nginx.service" in rule
    assert "systemctl stop ssh.service" in rule
    assert "/usr/bin/apt-get install -y -- curl" in rule
    assert "ALL" in rule and "NOPASSWD: ALL" not in rule
    assert "sudoers" not in json.dumps(result["steps"])
    with pytest.raises(VmloomError):
        prepare_instructions("srv", "ssh-ed25519 AAAA", user="vmloom;id")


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
