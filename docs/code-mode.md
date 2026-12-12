# Code Mode

`vmloom serve` exposes three meta-tools instead of dozens of individual ones:

- `search` — find tools by keyword;
- `get_schema` — the typed signature of a tool;
- `execute` — run a short script that chains tool calls.

Example script written by the AI:

```python
vms = (await call_tool("vm_list", {"state": "poweroff"}))["vms"]
for v in vms:
    await call_tool("vm_start", {"vm": f'{v["provider"]}:{v["name"]}', "dry_run": True})
```

Every call goes through the same guard: permission level, allow-list, per-VM ceiling, **change-rate limit**, audit log. Limits on tool calls per script and script duration also apply (`limits:` in the configuration). `exposure: direct` (or `VMLOOM_EXPOSURE=direct`) makes all 26 tools visible instead, for debugging.

## Sandbox

`sandbox: auto` uses Monty when it can start, otherwise vmloom's **built-in interpreter**, which needs no external program. Windows application control can block `monty.exe`; vmloom detects this and falls back automatically. `vmloom doctor` shows the active engine; `sandbox: monty` refuses to start if Monty is unavailable.

The built-in interpreter never uses `exec` or `eval`: it walks the syntax tree and runs only what is allowed (no module loading, no `def`/`class`, no attribute access to private names; allow-listed functions and methods; simple value types; step, duration and size limits). It is covered by attack tests but is **recent code**; Monty is preferred when it works.
