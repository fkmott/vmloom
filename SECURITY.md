# Security model

*Résumé en français : voir la section « En bref (FR) » en bas de page.*

## Principles

1. **Read-only by default.** Destructive operations require the `full` mode and a typed confirmation.
2. **One path.** MCP (and therefore Code Mode) and the CLI go through the same layer (`Service`): same rules, same audit (`source: mcp|cli|installer`, `tty`).
3. **No shell.** Commands are argument lists. The few free parameters are validated (a snapshot name can never be a disguised option). A VM is never designated by a path supplied by the caller: only names and identifiers **discovered** from the hypervisor are accepted.
4. **Only a human raises the ceiling.**

## Layers (each can only restrict the previous one)

| Layer | Controlled by | Effect |
|---|---|---|
| System policy (`%PROGRAMDATA%\vmloom\policy.yaml`, `/etc/vmloom/policy.yaml`) | administrator | `max_mode`, allow-list, per-VM ceilings |
| `config.yaml`: `mode` | user (`vmloom permissions --set`) | **ceiling** for the AI and the CLI |
| `VMLOOM_MODE`, `--mode` | MCP client / command line | can only **lower** it (otherwise: error) |
| `policy.allow`, `policy.vms` | user | visible VMs; per-VM ceiling (e.g. `prod-*: read`) |
| `limits.max_mutations_per_minute` | user | slows down script loops; `max_tool_calls` / `script_timeout_s` bound Code Mode |

An unreadable or invalid system policy makes vmloom **refuse to start** (fail closed).

## Verified results, health, logs

- Actions return `verified`, `completed_unverified` or `planned`; an action is only “successful” if the expected state was read back.
- `vm_health` and `vm_logs` are **read-only**: they read local VM files (existence, tail of the log, ≤ 300 lines / 64 KB) and change nothing. The inventory journal (`inventory.json`) is a vmloom file next to the configuration.
- The libvirt URI comes **only from the configuration**, never from the AI, and is validated (`qemu`/`test` schemes, no spaces, no `--`).

## Guests, plans, remote hypervisors

- **SSH**: key only (`BatchMode`, no password), host keys in vmloom's own `known_hosts`, **fixed commands** (the caller never supplies text run in the guest), host/user/port validated (no `-o…`, no `;`). The AI never creates keys: only `vmloom guest prepare`, run by a human, does.
- **Probes** (`guest_probe`, exec level): targets validated and restricted to lab ranges (private IPs, dotless names, `.lan`/`.local`) unless `guest.allow_public_probes` is set.
- **Plans**: typed steps only, sealed by a SHA-256 fingerprint; **human approval in a terminal** (no MCP tool can approve); one approval = one execution, time-limited; one plan per VM at a time; each step goes back through permissions, the change-rate limit, the audit log and state verification; stop at the first failure.
- **Hyper-V**: the VM name is passed through `$env:VMLOOM_VM`, never in the script, and must exist in the real list (wildcards in `Get-VM -Name` are neutralized).
- **Proxmox**: the token secret comes from an environment variable (never the configuration, logs or recordings); only whitelisted routes and form fields are sent; TLS verified by default — pin the SHA-256 `fingerprint` or `ca_file` for self-signed certificates.
- **Collection kit and validation**: reports are anonymized (VM names, folders, UUIDs, MACs, IPs, user names). The mapping to real names stays in a private folder that must never be shared. Collection scripts are read-only; the scenario and `validate --live` create and delete **one** throwaway VM, and only that VM is ever the target of a modifying command.

## Built-in script interpreter (Code Mode fallback)

When Monty cannot start (for example `monty.exe` blocked by Windows), vmloom runs the AI's scripts with its own interpreter (`sandbox.py`). It never uses `exec`/`eval`: it walks the syntax tree and runs only what is allowed (no imports, `def`/`class`, attribute access or `__` names; allow-listed functions and methods; simple value types). Limits apply to steps, script duration (excluding tool waits), string/list sizes, ranges and powers. It is covered by attack tests but is **recent code**; Monty remains preferred when it works. `sandbox: monty` (strict) refuses to start if Monty is unavailable.

## Known limits

- **An AI that has a shell under your account** can edit your `config.yaml` or type the confirmation of `permissions --set`. The confirmation stops accidents and calls without a terminal, **not** a determined agent. The real barrier is the **system policy**, whose write access should be reserved to an administrator (`vmloom doctor` warns if your account can write it). Do not give an agent a terminal on a machine where these limits matter.
- The audit log is a local file: it informs, it is not tamper-proof.
- There is no per-script identifier in the audit log yet, and no human confirmation per action beyond the typed confirmation for destructive ones.
- Hypervisor-specific limits (VMware cannot report *paused*, and a snapshot restore result cannot be read back) are listed in [`docs/hypervisors.md`](docs/hypervisors.md).

## Reporting a vulnerability

Please use **GitHub private vulnerability reporting** (repository → *Security* → *Report a vulnerability*) and do not open a public issue. Include the vmloom version, the hypervisor and a minimal reproduction. We aim to acknowledge reports within a few days.

## En bref (FR)

Lecture seule par défaut ; un seul chemin pour MCP et CLI (mêmes règles, même audit) ; pas de shell ; **seul un humain relève le plafond** (terminal + confirmation tapée) ; politique système verrouillable par un administrateur ; résultats `verified` / `completed_unverified` / `planned` ; plans approuvés par l'humain, jamais par un outil MCP ; rapports de validation anonymisés. Limite honnête : une IA qui a un shell sous votre compte peut contourner le plafond — la barrière réelle est la politique système. Signalement de faille : *GitHub private vulnerability reporting*.
