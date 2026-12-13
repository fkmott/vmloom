# Connecting AI tools

vmloom speaks MCP over stdio. One command writes the entry for your tool without touching the rest of the file; a timestamped backup is kept, a file that is not plain JSON/TOML (for example with comments) is **never** modified, and `vmloom client remove --target …` removes only vmloom's own entries.

After installing vmloom with pip, use the commands below. The helper records the current Python interpreter in the client config. If you run it through `uvx`, that entry will point to uv's cached interpreter; for a persistent client configuration using `uvx`, use the manual example below instead.
The manual `uvx` setup requires `uv` to be available, but does not require a persistent vmloom installation.

| Tool | Command | File written |
|---|---|---|
| VS Code / GitHub Copilot | `vmloom client add --target vscode` | `.vscode/mcp.json` (key `servers`) |
| Claude Code | `vmloom client add --target portable` | `.mcp.json` (key `mcpServers`) |
| Claude Desktop | `vmloom client add --target claude-desktop` | `claude_desktop_config.json` (per-OS path); restart the app |
| Cursor | `--target cursor` / `cursor-global` | `.cursor/mcp.json` / `~/.cursor/mcp.json` |
| Gemini CLI | `--target gemini` / `gemini-global` | `.gemini/settings.json` / `~/.gemini/settings.json` |
| Codex | `--target codex` / `codex-global` | `.codex/config.toml` / `~/.codex/config.toml` (a delimited block) |

Claude Code can also add the server without a file:

```bash
claude mcp add vmloom-read --env VMLOOM_MODE=read -- uvx vmloom serve    # add --scope user for all projects
```

A manual `mcpServers` entry can also launch vmloom with `uvx`:

```json
{
  "mcpServers": {
    "vmloom-read": {
      "command": "uvx",
      "args": ["vmloom", "serve"],
      "env": {
        "VMLOOM_MODE": "read"
      }
    }
  }
}
```

## Three entries, one ceiling

Each tool receives `vmloom-read`, `vmloom-exec` and `vmloom-full`. They differ only by `VMLOOM_MODE`, which can **lower** but never raise the ceiling set in your configuration: an entry above the ceiling refuses to start and tells you which command to run (`vmloom permissions --set <mode>`). Start with `vmloom-read`.

## What is verified

The file formats above were checked against each tool's documentation (VS Code, Claude Code, Claude Desktop, Cursor, [Gemini CLI](https://github.com/google-gemini/gemini-cli/blob/main/docs/tools/mcp-server.md), [Codex](https://learn.chatgpt.com/docs/extend/mcp.md?surface=cli)) and by automated tests of the files vmloom writes. They have **not** yet all been exercised inside each application. If a tool rejects an entry, please open an issue with the tool's version and message.

Notes: Codex stops a server that takes more than 10 s to start by default, so vmloom writes `startup_timeout_sec = 30`. Gemini CLI starts stdio servers only in trusted folders (`gemini trust`). Server names use hyphens on purpose.

## Skills for VS Code / Copilot

`vmloom skills install` writes eight `/vm-*` commands (`/vm-diagnose`, `/vm-list`, `/vm-power`, `/vm-snapshot`, `/vm-change-plan`, `/vm-inspect`, `/vm-verify-services`, `/vm-explain-error`) that teach the assistant how to use vmloom: read first, never claim success without `verified`, never ask for a password.
