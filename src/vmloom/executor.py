"""Les providers CONSTRUISENT des commandes ; l'exécuteur les lance (ou les simule)."""
from __future__ import annotations
import asyncio, os, shlex
from dataclasses import dataclass
from typing import Protocol

from .errors import ExecError

MAX_OUT = 256 * 1024


@dataclass(frozen=True)
class Command:
    bin: str
    args: tuple[str, ...]
    timeout: float = 30.0
    mutating: bool = False
    env: tuple[tuple[str, str], ...] = ()

    def display(self) -> str:
        return shlex.join([self.bin, *self.args])


@dataclass
class Result:
    stdout: str
    stderr: str = ""
    returncode: int = 0


def _clean(raw: bytes) -> str:
    """Décode et normalise les fins de ligne Windows (CRLF -> LF)."""
    return raw.decode("utf-8", "replace").replace("\r\n", "\n").replace("\r", "\n").strip()


class Executor(Protocol):
    async def run(self, cmd: Command) -> Result: ...


HANDLERS: dict = {}     # bin spécial (« @proxmox/hôte ») -> coroutine(Command) -> Result ; le secret reste dans le gestionnaire


class SubprocessExecutor:
    """Pas de shell : liste d'arguments uniquement (pas d'injection)."""

    async def run(self, cmd: Command) -> Result:
        handler = HANDLERS.get(cmd.bin)
        if handler is not None:
            return await handler(cmd)
        try:
            proc = await asyncio.create_subprocess_exec(
                cmd.bin, *cmd.args,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                env={**os.environ, **dict(cmd.env)} if cmd.env else None,
            )
        except FileNotFoundError:
            from .errors import VmloomError
            raise VmloomError("tool_missing", bin=cmd.bin)
        try:
            out, err = await asyncio.wait_for(proc.communicate(), cmd.timeout)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            raise ExecError("exec_failed", code=-1, detail=f"timeout after {cmd.timeout}s")
        res = Result(
            _clean(out[:MAX_OUT]),
            _clean(err[:MAX_OUT]),
            proc.returncode or 0,
        )
        if res.returncode != 0:
            raise ExecError("exec_failed", code=res.returncode, detail=res.stderr or res.stdout)
        return res


class PlanExecutor:
    """Dry-run : les lectures sont réelles, les modifications sont seulement notées."""

    def __init__(self, real: Executor):
        self.real, self.planned = real, []

    async def run(self, cmd: Command) -> Result:
        if cmd.mutating:
            self.planned.append(cmd.display())
            return Result("")
        return await self.real.run(cmd)


class RecordingExecutor:
    """Enregistre chaque commande et sa sortie brute (pour `vmloom valider`). Rien n'est modifié."""

    def __init__(self, real: Executor):
        self.real, self.records = real, []

    async def run(self, cmd: Command) -> Result:
        rec = {"bin": cmd.bin, "args": list(cmd.args), "mutating": cmd.mutating}
        try:
            res = await self.real.run(cmd)
            rec.update(stdout=res.stdout, stderr=res.stderr, returncode=res.returncode)
            return res
        except Exception as e:
            rec["error"] = str(e)
            raise
        finally:
            self.records.append(rec)
