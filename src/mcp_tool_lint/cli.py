"""mcp-tool-lint — will the model actually use your MCP tools correctly?

A tool the model can't understand is a tool it won't call — or calls
wrong. mcp-tool-lint scores every tool definition a server exposes:
missing/vague descriptions, undocumented parameters, broken schemas,
confusable near-duplicate tools, bloated definitions that eat context.
For MCP server authors (CI gate) and for users auditing what they install.

Input: live servers from your MCP configs, or a saved tools/list JSON.
Zero dependencies.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import select
import subprocess
import sys
import time
from pathlib import Path

PROTOCOL_VERSIONS = ["2025-03-26", "2025-06-18", "2024-11-05"]
VAGUE = {"do", "run", "process", "handle", "manage", "execute", "perform",
         "action", "operation", "stuff", "thing", "util", "helper"}
NAME_OK = re.compile(r"^[a-z][a-z0-9_]{1,63}$")


def config_paths() -> list[Path]:
    home = Path.home()
    return [home / ".claude.json",
            home / ".config/Claude/claude_desktop_config.json",
            home / "Library/Application Support/Claude/claude_desktop_config.json",
            home / ".cursor/mcp.json",
            Path(".mcp.json"), Path(".cursor/mcp.json"), Path(".vscode/mcp.json")]


def load_servers(extra: list[str]) -> dict[str, dict]:
    servers: dict[str, dict] = {}
    for p in config_paths() + [Path(e) for e in extra]:
        try:
            data = json.loads(p.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        for key in ("mcpServers", "servers"):
            for name, cfg in (data.get(key) or {}).items():
                servers.setdefault(name, cfg)
        for proj in (data.get("projects") or {}).values():
            for name, cfg in (proj.get("mcpServers") or {}).items():
                servers.setdefault(name, cfg)
    return servers


def list_tools(cfg: dict, timeout: int = 20) -> list[dict]:
    if not cfg.get("command"):
        raise ValueError("remote/http server — pass --tools with a saved tools/list")
    env = {**os.environ, **{k: str(v) for k, v in (cfg.get("env") or {}).items()}}
    last = None
    for version in PROTOCOL_VERSIONS:
        proc = subprocess.Popen([cfg["command"], *(cfg.get("args") or [])],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, text=True, env=env)
        deadline = time.time() + timeout
        try:
            def send(o):
                proc.stdin.write(json.dumps(o) + "\n"); proc.stdin.flush()

            def recv(want):
                while time.time() < deadline:
                    ready, _, _ = select.select(
                        [proc.stdout], [], [], max(0, deadline - time.time()))
                    if not ready:
                        break
                    line = proc.stdout.readline()
                    if not line:
                        break
                    try:
                        msg = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if msg.get("id") == want:
                        return msg
                raise TimeoutError("no response")

            send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                "protocolVersion": version, "capabilities": {},
                "clientInfo": {"name": "mcp-tool-lint", "version": "0.1.0"}}})
            init = recv(1)
            if "error" in init:
                last = ConnectionError(str(init["error"]))
                continue
            send({"jsonrpc": "2.0", "method": "notifications/initialized"})
            tools, cursor, rid = [], None, 2
            while True:
                send({"jsonrpc": "2.0", "id": rid, "method": "tools/list",
                      "params": {"cursor": cursor} if cursor else {}})
                msg = recv(rid)
                result = msg.get("result") or {}
                tools.extend(result.get("tools") or [])
                cursor = result.get("nextCursor")
                rid += 1
                if not cursor:
                    return tools
        finally:
            proc.kill()
    raise last or TimeoutError("handshake failed")


class Issue:
    def __init__(self, level, tool, rule, msg):
        self.level, self.tool, self.rule, self.msg = level, tool, rule, msg

    def as_dict(self):
        return {"level": self.level, "tool": self.tool,
                "rule": self.rule, "message": self.msg}


def walk_params(schema, path="", depth=0):
    """Yield (path, subschema) for every property in a JSON schema."""
    if not isinstance(schema, dict) or depth > 6:
        return
    for name, sub in (schema.get("properties") or {}).items():
        p = f"{path}.{name}" if path else name
        yield p, sub if isinstance(sub, dict) else {}
        yield from walk_params(sub, p, depth + 1)
    items = schema.get("items")
    if isinstance(items, dict):
        yield from walk_params(items, path + "[]", depth + 1)


def lint_tool(tool: dict, issues: list[Issue]) -> None:
    name = tool.get("name") or "?"
    desc = (tool.get("description") or "").strip()
    schema = tool.get("inputSchema") or {}

    def add(level, rule, msg):
        issues.append(Issue(level, name, rule, msg))

    if not NAME_OK.match(name):
        add("warn", "name-format",
            "name should be snake_case, start with a letter, ≤64 chars — "
            "some clients reject or mangle other names")
    if len(name) < 3 or name.lower() in VAGUE:
        add("error", "name-vague", "name tells the model nothing about what it does")
    if not desc:
        add("error", "desc-missing",
            "no description — the model has only the name to guess from")
    elif len(desc) < 20:
        add("warn", "desc-short",
            f"description is {len(desc)} chars; say what it does, when to "
            "use it, and what it returns")
    if len(desc) > 2000:
        add("warn", "desc-bloat",
            f"description is {len(desc):,} chars (~{len(desc)//4:,} tokens on "
            "every request) — trim examples/boilerplate")
    if desc and desc.lower().rstrip(".") == name.replace("_", " "):
        add("warn", "desc-echoes-name", "description just restates the name")
    if not schema:
        add("error", "schema-missing", "no inputSchema")
        return
    if schema.get("type") not in (None, "object"):
        add("error", "schema-type",
            f"inputSchema type is {schema.get('type')!r}, MCP expects \"object\"")
    props = schema.get("properties") or {}
    for req in schema.get("required") or []:
        if req not in props:
            add("error", "schema-required-ghost",
                f"required parameter {req!r} is not defined in properties — "
                "the model can never satisfy it correctly")
    for path, sub in walk_params(schema):
        if not (sub.get("description") or "").strip():
            add("warn", "param-undocumented",
                f"parameter {path!r} has no description")
        if "type" not in sub and not any(
                k in sub for k in ("enum", "$ref", "anyOf", "oneOf", "allOf")):
            add("warn", "param-untyped",
                f"parameter {path!r} has no type — the model will guess formats")
        enum = sub.get("enum")
        if isinstance(enum, list) and len(enum) == 1:
            add("info", "enum-single",
                f"parameter {path!r} enum has one value; make it a default instead")
        if "default" in sub and "type" in sub:
            t, d = sub["type"], sub["default"]
            ok = {"string": str, "integer": int, "number": (int, float),
                  "boolean": bool, "array": list, "object": dict}.get(t)
            if ok and not isinstance(d, ok) or (t == "integer" and isinstance(d, bool)):
                add("error", "default-type-mismatch",
                    f"parameter {path!r} default {d!r} is not a {t}")
    if len(props) > 12:
        add("info", "many-params",
            f"{len(props)} top-level parameters — consider splitting the tool")
    size = len(json.dumps(tool, separators=(",", ":")))
    if size > 6000:
        add("warn", "definition-bloat",
            f"definition is ~{size//4:,} tokens, paid on every request")
    if not tool.get("annotations"):
        add("info", "annotations-missing",
            "no annotations (readOnlyHint/destructiveHint) — clients can't "
            "tell safe calls from destructive ones")


def lint_server(tools: list[dict]) -> tuple[int, list[Issue]]:
    issues: list[Issue] = []
    names = [t.get("name", "?") for t in tools]
    for n in sorted({n for n in names if names.count(n) > 1}):
        issues.append(Issue("error", n, "duplicate-name",
                            "tool name appears more than once"))
    for tool in tools:
        lint_tool(tool, issues)
    # Confusable pairs: near-identical descriptions -> model picks wrong.
    descs = [(t.get("name", "?"),
              set(re.findall(r"[a-z]{3,}", (t.get("description") or "").lower())))
             for t in tools]
    for i in range(len(descs)):
        for j in range(i + 1, len(descs)):
            a, b = descs[i][1], descs[j][1]
            if len(a) >= 5 and len(b) >= 5:
                sim = len(a & b) / len(a | b)
                if sim > 0.75:
                    issues.append(Issue(
                        "warn", descs[i][0], "confusable",
                        f"description {sim:.0%} similar to {descs[j][0]!r} — "
                        "the model will mix these up; differentiate when to use each"))
    if len(tools) > 50:
        issues.append(Issue("warn", "-", "tool-count",
                            f"{len(tools)} tools — accuracy drops and context "
                            "cost soars; consider toolsets/scoping"))
    penalty = sum({"error": 10, "warn": 4, "info": 1}[i.level] for i in issues)
    per_tool = penalty / max(1, len(tools))
    score = max(0, round(100 - per_tool * 4))
    return score, issues


def grade(score: int) -> str:
    return ("A" if score >= 90 else "B" if score >= 75 else
            "C" if score >= 60 else "D" if score >= 40 else "F")


def main() -> None:
    ap = argparse.ArgumentParser(
        prog="mcp-tool-lint",
        description="Score MCP tool definitions: will the model use them correctly?")
    ap.add_argument("--config", action="append", default=[],
                    help="extra MCP config file (repeatable)")
    ap.add_argument("--tools", metavar="FILE",
                    help="lint a saved tools/list JSON instead of live servers "
                         "('-' for stdin)")
    ap.add_argument("--server", help="only lint this server name")
    ap.add_argument("--fail-under", type=int, metavar="SCORE",
                    help="exit 2 if any server scores below SCORE (CI gate)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    targets: dict[str, list[dict]] = {}
    if args.tools:
        raw = sys.stdin.read() if args.tools == "-" else Path(args.tools).read_text()
        data = json.loads(raw)
        if isinstance(data, dict):
            tools = (data.get("result") or data).get("tools") or []
        else:
            tools = data
        targets["tools.json"] = tools
    else:
        servers = load_servers(args.config)
        if args.server:
            servers = {k: v for k, v in servers.items() if k == args.server}
        if not servers:
            print("No MCP servers found. Pass --config or --tools tools.json.")
            return
        for name, cfg in sorted(servers.items()):
            try:
                targets[name] = list_tools(cfg)
            except Exception as e:
                print(f"{name}: ⚠️  {str(e)[:120]}", file=sys.stderr)

    report, worst = {}, 100
    for name, tools in targets.items():
        score, issues = lint_server(tools)
        worst = min(worst, score)
        report[name] = {"tools": len(tools), "score": score,
                        "grade": grade(score),
                        "issues": [i.as_dict() for i in issues]}
        if not args.json:
            print(f"\n{name}: {len(tools)} tools — score {score}/100 ({grade(score)})")
            icon = {"error": "✗", "warn": "⚠", "info": "·"}
            for i in sorted(issues, key=lambda x: (x.level != "error",
                                                   x.level != "warn", x.tool)):
                print(f"  {icon[i.level]} {i.tool}: {i.msg} [{i.rule}]")
            if not issues:
                print("  ✓ clean")
    if args.json:
        print(json.dumps(report, indent=2))
    if args.fail_under is not None and worst < args.fail_under:
        print(f"\n⚠️  worst score {worst} below gate {args.fail_under}")
        sys.exit(2)


if __name__ == "__main__":
    main()
