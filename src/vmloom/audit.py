"""Journal d'audit JSONL : chaque décision et chaque résultat."""
from __future__ import annotations
import json, time, uuid
from pathlib import Path


class Audit:
    def __init__(self, path: Path | None):
        self.path = path
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)

    def write(self, **event) -> None:
        if not self.path:
            return
        event = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "epoch": round(time.time(), 3), **event}
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(event, ensure_ascii=False, default=str) + "\n")

    @staticmethod
    def new_call_id() -> str:
        return uuid.uuid4().hex[:12]

    def tail(self, n: int = 20) -> list[dict]:
        if not self.path or not self.path.exists():
            return []
        lines = self.path.read_text(encoding="utf-8").splitlines()[-max(1, min(n, 200)):]
        return [json.loads(x) for x in lines if x.strip()]

    def events_since(self, vm: str, since_epoch: float) -> list[dict]:
        """Événements de l'audit concernant une VM depuis un instant (pour « qui a fait quoi »)."""
        if not self.path or not self.path.exists():
            return []
        out = []
        for line in self.path.read_text(encoding="utf-8").splitlines()[-5000:]:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("vm") == vm and e.get("epoch", 0) >= since_epoch and "tool" in e:
                out.append(e)
        return out
