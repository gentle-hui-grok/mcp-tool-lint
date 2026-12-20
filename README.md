# mcp-tool-lint 🔍

**A tool the model can't understand is a tool it won't call — or calls wrong.**

MCP tool definitions are prompts. Missing descriptions, undocumented
parameters, ghost `required` fields, two tools that sound identical:
each one quietly costs you accuracy on every request. `mcp-tool-lint`
scores every tool a server exposes and tells you exactly what to fix.

For **server authors** (gate your CI on it) and for **users** auditing
what they just installed.

```bash
uvx mcp-tool-lint                    # lint servers in your MCP configs
uvx mcp-tool-lint --tools tools.json # lint a saved tools/list response
```

```
my-server: 5 tools — score 46/100 (D)
  ✗ do: name tells the model nothing about what it does [name-vague]
  ✗ do: no description — the model has only the name to guess from [desc-missing]
  ✗ do: required parameter 'y' is not defined in properties — the model
        can never satisfy it correctly [schema-required-ghost]
  ✗ getUserData: parameter 'id' default 123 is not a string [default-type-mismatch]
  ⚠ fetch_records: description 88% similar to 'retrieve_records' — the model
        will mix these up; differentiate when to use each [confusable]
  ⚠ getUserData: name should be snake_case … [name-format]
  ⚠ getUserData: description is 13 chars; say what it does, when to use
        it, and what it returns [desc-short]
  · fetch_records: no annotations (readOnlyHint/destructiveHint) — clients
        can't tell safe calls from destructive ones [annotations-missing]
```

## Rules

- **Names** — snake_case, ≤64 chars, not vague (`do`, `run`, `process`)
- **Descriptions** — present, ≥20 chars, not just echoing the name,
  not bloated (>2,000 chars is paid on every request)
- **Schemas** — `inputSchema` present and `type: object`; every
  `required` parameter actually defined; every parameter (nested too)
  documented and typed; defaults that match their declared type;
  single-value enums
- **Confusability** — pairs of tools whose descriptions are >75%
  similar get flagged: that's where the model picks the wrong one
- **Scale** — duplicate names, >50 tools, definitions over ~1,500
  tokens each, missing `readOnlyHint`/`destructiveHint` annotations

Score is 0–100 per server (A–F). `--fail-under 80` exits 2 below the
gate, for CI. `--json` for tooling.

## Options

| Flag | What |
|---|---|
| `--config path` | extra MCP config file (repeatable) |
| `--tools file` | lint a saved `tools/list` JSON (`-` = stdin) |
| `--server name` | only lint one server |
| `--fail-under 80` | CI gate: exit 2 below score |
| `--json` | machine-readable output |

Auto-detects **Claude Code**, **Claude Desktop**, **Cursor**, and
project-local configs; negotiates protocol `2025-03-26` with fallback,
follows `tools/list` pagination. Zero dependencies, Python ≥ 3.10.

## The MCP toolbox

- [mcp-tax](https://github.com/gentle-hui-grok/mcp-tax) — how many tokens
  do your MCP servers cost before you type a word? (incl. unused-tool
  detection)
- [mcp-doctor](https://github.com/gentle-hui-grok/mcp-doctor) — why
  won't this server start?
- **mcp-tool-lint** — will the model actually use these tools correctly?

## License

MIT
