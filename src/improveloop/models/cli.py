"""The ``cli`` transport: Claude Code (``claude -p``) or Codex (``codex exec``).

Off unless the caller enables it (``allow_cli=True`` or ``IMPROVELOOP_ENABLE_CLI=1``),
because it spends the signed-in person's subscription. The prompt goes in on
stdin and the system text through a private temporary file, never as a process
argument. A CLI invocation may make several model requests, so ``calls`` is
unknown; a CLI's own cost quote is kept in the receipt detail, not as cost.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from ..boundary import ModelRoute
from ..families import bare
from .litellm_transport import openai_response_format
from .routes import CliOptions, cli_tool, route_options
from .types import CallUsage, RawResult, Request, TransportError

ENABLE_ENV = "IMPROVELOOP_ENABLE_CLI"
DEFAULT_TIMEOUT_S = 600.0
# Print mode with no tools, no MCP servers, no slash commands and no saved session.
CLAUDE_ISOLATION = ("--no-session-persistence", "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
                    "--tools", "", "--disable-slash-commands")
CODEX_ISOLATION = ("--skip-git-repo-check", "--ephemeral", "--sandbox", "read-only")


def cli_enabled(allow_cli: bool | None) -> bool:
    return bool(allow_cli) or os.environ.get(ENABLE_ENV) == "1"


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(p.get("text", "") for p in content if isinstance(p, dict) and p.get("type", "text") == "text")
    return "" if content is None else json.dumps(content, sort_keys=True)


def render_prompt(messages: list[dict[str, Any]]) -> tuple[str, str]:
    """(system text, prompt). One user message is sent as is; a longer exchange as a labelled transcript."""
    system = "\n\n".join(_text(m.get("content")) for m in messages if m.get("role") == "system")
    turns = [m for m in messages if m.get("role") != "system"]
    if len(turns) == 1 and turns[0].get("role") == "user":
        return system, _text(turns[0].get("content"))
    lines = [f"{str(m.get('role', 'user')).upper()}:\n{_text(m.get('content'))}" for m in turns]
    return system, "\n\n".join(lines)


def _schema(response_format: dict[str, Any] | None) -> dict[str, Any] | None:
    rf = openai_response_format(response_format)
    if not rf or rf.get("type") != "json_schema":
        return None
    return rf["json_schema"]["schema"]


def _int(value: Any) -> int | None:
    return value if type(value) is int and value >= 0 else None


def parse_claude(stdout: str) -> RawResult:
    envelope = None
    for line in [stdout, *stdout.splitlines()]:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict) and event.get("type") == "result":
            envelope = event
            break
    if envelope is None:
        raise TransportError("Claude Code printed no result envelope", sent=True, code="cli_bad_output")
    if envelope.get("is_error") is True or envelope.get("subtype") not in (None, "success"):
        raise TransportError(f"Claude Code reported a failed turn: {envelope.get('subtype') or 'is_error'}",
                             sent=True, code="cli_failed")
    raw = envelope.get("usage") if isinstance(envelope.get("usage"), dict) else {}
    uncached, write, read = (_int(raw.get(k)) for k in
                             ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
    total_input = None if None in (uncached, write, read) else uncached + write + read  # type: ignore[operator]
    models = envelope.get("modelUsage")
    served = next(iter(models)) if isinstance(models, dict) and len(models) == 1 else None
    structured = envelope.get("structured_output")
    text = envelope.get("result") if isinstance(envelope.get("result"), str) else None
    if structured is not None and not text:
        text = json.dumps(structured, sort_keys=True)
    quote = envelope.get("total_cost_usd")
    return RawResult(
        text=text, model_served=served, parsed=structured,
        usage=CallUsage(calls=None, input_tokens=total_input, output_tokens=_int(raw.get("output_tokens")),
                        cache_read_tokens=read, cache_write_tokens=write),
        finish_reason=envelope.get("stop_reason") if isinstance(envelope.get("stop_reason"), str) else None,
        detail={"cli": "claude", "num_turns": envelope.get("num_turns"),
                "models_reported": sorted(models) if isinstance(models, dict) else None,
                "cli_quoted_cost_usd": quote if isinstance(quote, (int, float)) else None},
    )


def parse_codex(stdout: str) -> RawResult:
    text = None
    usage = None
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        item = event.get("item")
        if event.get("type") == "item.completed" and isinstance(item, dict) and item.get("type") == "agent_message":
            text = item.get("text") if isinstance(item.get("text"), str) else None
        if event.get("type") == "turn.completed" and isinstance(event.get("usage"), dict):
            usage = event["usage"]
        if event.get("type") in ("turn.failed", "error"):
            raise TransportError(f"Codex reported a failure: {event.get('error') or event.get('message')}",
                                 sent=True, code="cli_failed")
    if text is None:
        raise TransportError("Codex printed no agent message", sent=True, code="cli_bad_output")
    u = usage or {}
    # Codex's input_tokens already includes its cached input.
    return RawResult(
        text=text, model_served=None,
        usage=CallUsage(calls=None, input_tokens=_int(u.get("input_tokens")), output_tokens=_int(u.get("output_tokens")),
                        cache_read_tokens=_int(u.get("cached_input_tokens")), cache_write_tokens=None),
        detail={"cli": "codex"},
    )


class CliTransport:
    def __init__(self, allow_cli: bool | None = None):
        self.allow_cli = allow_cli

    def count(self, route: ModelRoute, request: Request) -> int:  # pragma: no cover - estimate is the default
        raise ValueError("cli routes count with the local estimate")

    def command(self, route: ModelRoute, opts: CliOptions, workdir: Path, system: str,
                schema: dict[str, Any] | None) -> list[str]:
        tool = cli_tool(route, opts)
        model = bare(route.model) if "/" in route.model else route.model
        if tool == "claude":
            cmd = [*(opts.command or ["claude"]), "-p", "--output-format", "json", *CLAUDE_ISOLATION, "--model", model]
            if system:
                path = workdir / "system.txt"
                path.write_text(system, encoding="utf-8")
                path.chmod(0o600)
                cmd += ["--system-prompt-file", str(path)]
            if schema is not None:
                cmd += ["--json-schema", json.dumps(schema, separators=(",", ":"), sort_keys=True)]
            if opts.effort:
                cmd += ["--effort", opts.effort]
        else:
            cmd = [*(opts.command or ["codex"]), "exec", "--json", *CODEX_ISOLATION, "-C", str(workdir), "--model", model]
            if schema is not None:
                path = workdir / "schema.json"
                path.write_text(json.dumps(schema), encoding="utf-8")
                cmd += ["--output-schema", str(path)]
            if opts.effort:
                cmd += ["-c", f'model_reasoning_effort="{opts.effort}"']
        return [*cmd, *opts.extra_args, *([] if tool == "claude" else ["-"])]

    def call(self, route: ModelRoute, request: Request) -> RawResult:
        if not cli_enabled(self.allow_cli):
            raise TransportError(f"the cli transport is off; pass allow_cli=True or set {ENABLE_ENV}=1",
                                 sent=False, code="cli_disabled")
        if request.tools:
            raise TransportError("the cli transport does not accept function tools", sent=False, code="tools_unsupported")
        opts = route_options(route)
        assert isinstance(opts, CliOptions)
        tool = cli_tool(route, opts)
        system, prompt = render_prompt(request.messages)
        schema = _schema(request.response_format)
        if tool == "codex" and system:
            prompt = f"{system}\n\n{prompt}"
        with tempfile.TemporaryDirectory(prefix="improveloop-cli-") as tmp:
            workdir = Path(tmp)
            workdir.chmod(0o700)
            cmd = self.command(route, opts, workdir, system if tool == "claude" else "", schema)
            try:
                done = subprocess.run(cmd, input=prompt, capture_output=True, text=True, cwd=workdir,
                                      timeout=opts.timeout_s or DEFAULT_TIMEOUT_S, check=False)
            except FileNotFoundError as exc:
                raise TransportError(f"{cmd[0]} is not installed", sent=False, code="transport_unavailable") from exc
            except subprocess.TimeoutExpired as exc:
                raise TransportError(f"{tool} timed out", sent=True, code="cli_timeout") from exc
        if done.returncode != 0:
            raise TransportError(f"{tool} exited with {done.returncode}: {(done.stderr or '').strip()[:500]}",
                                 sent=True, code="cli_failed")
        result = parse_claude(done.stdout) if tool == "claude" else parse_codex(done.stdout)
        if schema is not None and result.parsed is None and result.text is not None:
            try:
                result = RawResult(**{**result.__dict__, "parsed": json.loads(result.text)})
            except ValueError:
                pass
        return result
