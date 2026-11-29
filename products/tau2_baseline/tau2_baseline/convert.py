"""Convert tau2's SimulationRun pieces into RunRecord parts.

Works on tau2 objects by attribute, so it needs no tau2 import of its own.
Rules it enforces (each has a test):

- Every tau2 termination reason maps onto the closed StopReason set; an
  unrecognised one maps to ``unknown``.
- A run that did not complete gets ``inconclusive`` product checks: censored
  is not failed, and tau2's zero reward for an early stop is not a verdict.
- Usage is a count or None. A missing cost, missing token count, or a zero
  cost reported for a call that used tokens (LiteLLM's answer for a model it
  cannot price) is unknown, never zero. Scripted roles made no call: zero.

Protected: this file turns tau2's grader output into product checks.
"""

from __future__ import annotations

from typing import Any, Iterable

from improveloop import ProductCheck, StopReason, StateSnapshot, Usage, canonical_sha256, snapshot
from improveloop.records import canonical_json

AGENT_ID = "agent"

STOP_REASONS: dict[str, StopReason] = {
    "user_stop": StopReason.completed,
    "agent_stop": StopReason.completed,
    # The agent broke tau2's protocol or made too many tool errors: that is the
    # product's own end and a behaviour outcome, graded by tau2 as a failure.
    "agent_error": StopReason.completed,
    "too_many_errors": StopReason.completed,
    "max_steps": StopReason.step_limit,
    "timeout": StopReason.time_limit,
    # The simulated user or the infrastructure failed: the outcome is unknown.
    "user_error": StopReason.error,
    "infrastructure_error": StopReason.error,
    "context_window_exceeded": StopReason.error,
    "unexpected_error": StopReason.error,
}


def map_stop_reason(termination: Any, *, cost_stop: bool = False) -> StopReason:
    if cost_stop:
        return StopReason.cost_limit
    value = getattr(termination, "value", termination)
    return STOP_REASONS.get(value, StopReason.unknown) if isinstance(value, str) else StopReason.unknown


# -- events ------------------------------------------------------------------

def _tool_call_event(actor: str, call: Any, at: str | None) -> dict:
    return {
        "actor": actor,
        "kind": "tool_call",
        "content": call.name,
        "data": {"to": "environment", "tool": call.name, "arguments": call.arguments, "call_id": call.id},
        "at": at,
    }


def _flatten(messages: Iterable[Any]) -> list[Any]:
    out = []
    for msg in messages:
        inner = getattr(msg, "tool_messages", None)
        out.extend(inner if inner is not None else [msg])
    return out


def events_from_messages(messages: Iterable[Any], agent_id: str = AGENT_ID) -> list[dict]:
    """Ordered events (without seq) from tau2's message list."""
    events: list[dict] = []
    for msg in _flatten(messages):
        role = getattr(msg, "role", None)
        at = getattr(msg, "timestamp", None)
        if role == "tool":
            requestor = getattr(msg, "requestor", "assistant")
            events.append({
                "actor": "environment",
                "kind": "tool_result",
                "content": msg.content,
                "data": {
                    "to": agent_id if requestor == "assistant" else "user",
                    "call_id": msg.id,
                    "error": bool(getattr(msg, "error", False)),
                    "execution_status": getattr(msg, "execution_status", "executed"),
                },
                "at": at,
            })
            continue
        if role not in ("assistant", "user"):
            events.append({"actor": "system", "kind": "note", "content": str(getattr(msg, "content", "")),
                           "data": {"tau2_role": str(role)}, "at": at})
            continue
        actor, to = (agent_id, "user") if role == "assistant" else ("user", agent_id)
        calls = list(getattr(msg, "tool_calls", None) or [])
        text = msg.content if getattr(msg, "content", None) else None
        model_call = getattr(msg, "raw_data", None) is not None or getattr(msg, "usage", None) is not None
        if text is not None or not calls:
            data = {"to": to, "model_call": model_call}
            if text is None:
                data["empty"] = True
            events.append({"actor": actor, "kind": "message", "content": text, "data": data, "at": at})
        events.extend(_tool_call_event(actor, call, at) for call in calls)
    return events


# -- product checks ------------------------------------------------------------

def _result(ok: bool, censored: bool) -> str:
    return "inconclusive" if censored else ("pass" if ok else "fail")


def product_checks(reward_info: Any, stop_reason: StopReason, *, scorer: str | None = None) -> list[ProductCheck]:
    """tau2's reward info as product checks. Censored or failed runs are inconclusive."""
    if reward_info is None:
        return []
    censored = stop_reason != StopReason.completed
    basis = [getattr(b, "value", b) for b in (reward_info.reward_basis or [])]
    note = (reward_info.info or {}).get("note") if isinstance(reward_info.info, dict) else None
    detail = f"reward basis {basis}" + (f"; {note}" if note else "")
    if censored:
        detail += f"; run stopped with {stop_reason.value}, so no verdict"
    checks = [ProductCheck(name="reward", result=_result(reward_info.reward == 1.0, censored),
                           value=float(reward_info.reward), detail=detail)]
    db = reward_info.db_check
    if db is not None:
        checks.append(ProductCheck(name="db_match", result=_result(bool(db.db_match), censored),
                                   value=float(db.db_reward), detail="end database equals the reference end database"))
    for i, ea in enumerate(reward_info.env_assertions or []):
        checks.append(ProductCheck(name=f"env_assertion:{i}", result=_result(bool(ea.met), censored),
                                   value=float(ea.reward), detail=str(ea.env_assertion)[:500]))
    seen: set[str] = set()
    counted = "ACTION" in basis
    for i, ac in enumerate(reward_info.action_checks or []):
        name = f"action:{ac.action.action_id}"
        if name in seen:
            name = f"{name}#{i}"
        seen.add(name)
        tool_type = getattr(ac.tool_type, "value", ac.tool_type)
        checks.append(ProductCheck(
            name=name, result=_result(bool(ac.action_match), censored), value=float(ac.action_reward),
            detail=f"{ac.action.name} ({tool_type}); {'counted in reward' if counted else 'diagnostic, not in reward basis'}",
        ))
    for i, cc in enumerate(reward_info.communicate_checks or []):
        checks.append(ProductCheck(name=f"communicate:{i}", result=_result(bool(cc.met), censored),
                                   detail=f"scorer {scorer or 'unknown'}; fact {cc.info!r}"[:500]))
    for i, nl in enumerate(reward_info.nl_assertions or []):
        checks.append(ProductCheck(name=f"nl_assertion:{i}", result=_result(bool(nl.met), censored),
                                   detail=str(nl.nl_assertion)[:500]))
    return checks


# -- usage ---------------------------------------------------------------------

def _cache_read(raw: Any) -> int | None:
    usage = raw.get("usage") if isinstance(raw, dict) else None
    if not isinstance(usage, dict):
        return None
    if isinstance(usage.get("cache_read_input_tokens"), int):
        return usage["cache_read_input_tokens"]
    details = usage.get("prompt_tokens_details")
    if isinstance(details, dict) and isinstance(details.get("cached_tokens"), int):
        return details["cached_tokens"]
    return None


def _sum_or_none(values: list[Any]) -> Any:
    return None if any(v is None for v in values) else sum(values)


def role_usage(messages: Iterable[Any], *, role: str, tau2_role: str, model: str, scripted: bool) -> Usage:
    """One role's usage from the messages it produced (tau2 role 'assistant' or 'user')."""
    if scripted:
        return Usage(role=role, model=model, calls=0, input_tokens=0, output_tokens=0, cache_read_tokens=0, cost_usd=0.0)
    called = [m for m in _flatten(messages) if getattr(m, "role", None) == tau2_role
              and (getattr(m, "raw_data", None) is not None or getattr(m, "usage", None) is not None)]
    inputs, outputs, costs, cached = [], [], [], []
    for m in called:
        u = m.usage if isinstance(m.usage, dict) else None
        tin = u.get("prompt_tokens") if u else None
        tout = u.get("completion_tokens") if u else None
        inputs.append(tin if isinstance(tin, int) else None)
        outputs.append(tout if isinstance(tout, int) else None)
        cost = m.cost
        if cost == 0.0 and ((tin or 0) + (tout or 0)) > 0:
            cost = None  # LiteLLM returns 0.0 for models it cannot price
        costs.append(float(cost) if cost is not None else None)
        cached.append(_cache_read(m.raw_data))
    return Usage(role=role, model=model, calls=len(called), input_tokens=_sum_or_none(inputs),
                 output_tokens=_sum_or_none(outputs), cache_read_tokens=_sum_or_none(cached),
                 cost_usd=_sum_or_none(costs))


def known_cost(messages: Iterable[Any]) -> tuple[float, bool]:
    """Spend so far on model calls in these messages, and whether any call's cost is unknown."""
    total, unknown = 0.0, False
    for m in _flatten(messages):
        if getattr(m, "role", None) not in ("assistant", "user"):
            continue
        if getattr(m, "raw_data", None) is None and getattr(m, "usage", None) is None:
            continue  # not a model call (fixed greeting, scripted turn)
        u = m.usage if isinstance(m.usage, dict) else {}
        tokens = (u.get("prompt_tokens") or 0) + (u.get("completion_tokens") or 0)
        if m.cost is None or (m.cost == 0.0 and tokens > 0):
            unknown = True
        else:
            total += float(m.cost)
    return total, unknown


# -- state ---------------------------------------------------------------------

def diff_state(before: dict, after: dict) -> list[dict]:
    """Record-level changes. Top-level dicts of records are compared record by record."""
    changes: list[dict] = []
    for key in sorted(set(before) | set(after)):
        b, a = before.get(key), after.get(key)
        if isinstance(b, dict) and isinstance(a, dict):
            for rid in sorted(set(b) | set(a), key=str):
                rb, ra = b.get(rid), a.get(rid)
                if rid not in b:
                    changes.append({"op": "add", "path": f"{key}/{rid}", "after": ra})
                elif rid not in a:
                    changes.append({"op": "remove", "path": f"{key}/{rid}", "before": rb})
                elif canonical_json(rb) != canonical_json(ra):
                    changes.append({"op": "update", "path": f"{key}/{rid}", "before": rb, "after": ra})
        elif key not in before:
            changes.append({"op": "add", "path": key, "after": a})
        elif key not in after:
            changes.append({"op": "remove", "path": key, "before": b})
        elif canonical_json(b) != canonical_json(a):
            changes.append({"op": "update", "path": key, "before": b, "after": a})
    return changes


def state_snapshot(state: dict, *, inline_limit: int, ref: str) -> StateSnapshot:
    """Inline the state when small; otherwise keep its hash and say where it comes from."""
    if len(canonical_json(state)) <= inline_limit:
        return snapshot(state)
    return StateSnapshot(sha256=canonical_sha256(state), data=None, ref=ref)
