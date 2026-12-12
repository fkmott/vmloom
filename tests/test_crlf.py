import asyncio
from conftest import FakeExecutor, make_service, VM_LIST, INFO
from vmloom.executor import Result
from vmloom.providers.virtualbox import parse_vm_list, summarize
from vmloom.errors import NotFoundError
import pytest


def test_parse_vm_list_crlf():
    out = VM_LIST.replace("\n", "\r\n")
    assert [n for n, _ in parse_vm_list(out)] == ["ubuntu-a", "debian-a", "prod-db"]


def test_summarize_crlf():
    vm = summarize("ubuntu-a", "u", INFO["ubuntu-a"].replace("\n", "\r\n"))
    assert vm.disks == ["C:\\vm\\a.vdi"] and vm.cpus == 2


class CrlfExecutor(FakeExecutor):
    async def run(self, cmd):
        r = await super().run(cmd)
        return Result(r.stdout.replace("\n", "\r\n"))


def test_list_with_crlf_executor(fake):
    s = make_service(CrlfExecutor())
    assert len(asyncio.run(s.vm_list())["vms"]) == 3


def test_human_error_mentions_cli_command():
    try:
        asyncio.run(make_service(FakeExecutor()).vm_info("nope"))
    except NotFoundError as e:
        assert "vm_list" in str(e)                    # MCP / IA : outil
        assert "vmloom lister" in e.localized("fr")   # humain : commande CLI


def test_disk_paths_unescaped():
    info = 'VMState="poweroff"\n"SATA-0-0"="C:\\\\Users\\\\Dell\\\\a.vdi"\n'
    assert summarize("x", "u", info).disks == ["C:\\Users\\Dell\\a.vdi"]
