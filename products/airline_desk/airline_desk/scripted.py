"""Scripted mode: a deterministic, rule-based responder. No model call.

The scripted desk exercises the real handoff path for free. It does not read
the airline policy; it exists to test plumbing and to make the seeded routing
failure visible without spend. A *flow* is one piece of work the customer asked
for (cancel reservations, change flights, book a trip, rename a passenger, set
checked bags). Each flow is triggered by the customer's words and needs certain
tools. On its turn an agent:

1. runs, in order, every triggered flow it has the tools for, until one needs a
   step (a tool call or a question for the customer);
2. otherwise, if its prompt has a ``## Routing`` section, routes by the first
   rule whose keywords appear in the customer's latest request
   (``- kw1, kw2 -> transfer_to_<agent>``), so a prompt change changes routing;
3. otherwise, for a triggered flow that is not done, hands off to an agent it
   may reach that has the flow's tools, else back to the entry agent;
4. otherwise reports what is done, or hands back to the entry agent.

A free scripted user for these runs lives in ``scripted_user.py``. The
customer's lines carry the details a flow needs (ids, flights, travellers);
amounts come from the environment's own search results.

The answer depends only on the messages, the agent's tools and its prompt, so
the same conversation always gets the same answer. Cost is a known zero.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable

from tau2.data_model.message import AssistantMessage, Message, ToolCall, ToolMessage, UserMessage

if TYPE_CHECKING:
    from .desk import AirlineDesk, DeskTool

USER_ID = re.compile(r"\b[a-z]+_[a-z]+_\d{3,5}\b")
RESERVATION_ID = re.compile(r"\b(?=[A-Z0-9]*[A-Z])[A-Z0-9]{6}\b")  # six capitals or digits, not a flight number
FLIGHT_NUMBER = re.compile(r"^HAT\d{3}$")
RENAME = re.compile(r"from ([A-Z][a-z]+) ([A-Z][a-z]+) to ([A-Z][a-z]+) ([A-Z][a-z]+)(?: \((\d{4}-\d{2}-\d{2})\))?")
RULE = re.compile(r"^\s*-\s*(.+?)\s*(?:->|→)\s*([A-Za-z0-9_]+)\s*$")
YES = re.compile(r"\b(yes|yeah|yep|please do|go ahead)\b", re.I)
PAYMENT = re.compile(r"\b(?:credit_card|gift_card|certificate)_\d+\b")
CABIN = re.compile(r"\b(basic economy|economy|business)\b", re.I)
FLIGHT_ON = re.compile(r"\b(HAT\d{3}) on (\d{4}-\d{2}-\d{2})\b")
LEG = re.compile(r"\b(HAT\d{3}) from ([A-Z]{3}) to ([A-Z]{3}) on (\d{4}-\d{2}-\d{2})\b")
TRIP = re.compile(r"\btrip from ([A-Z]{3}) to ([A-Z]{3})\b")
FLIGHT_TYPE = re.compile(r"\b(one[_ -]way|round[_ -]trip)\b", re.I)
TRAVELLER = re.compile(r"\b([A-Z][a-z]+) ([A-Z][a-z]+) \((\d{4}-\d{2}-\d{2})\)")
BOOK_BAGS = re.compile(r"\bwith (\d+) bags?\b")
TOTAL_BAGS = re.compile(r"\b(\d+) checked bags? in total\b")
PAID_BAGS = re.compile(r"\b(\d+) of them paid\b")
INSURANCE = re.compile(r"\b(no|with) insurance\b")

CLARIFY = "Could you tell me a bit more about what you need help with today?"
CANNOT = "I'm sorry, I can't help with that request right now."
ASK = "Please answer yes or no."
BAG_FEE = 50
INSURANCE_FEE = 30


# ---- reading the conversation ---------------------------------------------

def _user_texts(messages: list[Message]) -> list[tuple[int, str]]:
    return [(i, m.content) for i, m in enumerate(messages) if isinstance(m, UserMessage) and m.content]


def _reservation_ids(text: str) -> list[str]:
    out: list[str] = []
    for rid in RESERVATION_ID.findall(text):
        if not FLIGHT_NUMBER.match(rid) and rid not in out:
            out.append(rid)
    return out


def _last_reservation_id(messages: list[Message]) -> str | None:
    found = None
    for _, text in _user_texts(messages):
        ids = _reservation_ids(text)
        found = ids[-1] if ids else found
    return found


def _request(messages: list[Message], trigger: re.Pattern) -> str | None:
    """The latest customer message that triggered a flow."""
    hit = None
    for _, text in _user_texts(messages):
        if trigger.search(text):
            hit = text
    return hit


def _last(pattern: re.Pattern, messages: list[Message]) -> str | None:
    found = None
    for _, text in _user_texts(messages):
        hits = pattern.findall(text)
        found = hits[-1] if hits else found
    return found


def _tool_results(messages: list[Message]) -> list[tuple[ToolCall, ToolMessage]]:
    """Each executed (call, result) pair in order, matched by tool call id."""
    calls: dict[str, ToolCall] = {}
    out = []
    for m in messages:
        if isinstance(m, AssistantMessage) and m.tool_calls:
            for c in m.tool_calls:
                calls[c.id] = c
        elif isinstance(m, ToolMessage) and m.id in calls:
            out.append((calls[m.id], m))
    return out


def _result(messages: list[Message], tool: str, **args: Any) -> ToolMessage | None:
    hit = None
    for call, res in _tool_results(messages):
        if call.name == tool and not res.error and all(call.arguments.get(k) == v for k, v in args.items()):
            hit = res
    return hit


def _asked_at(messages: list[Message], phrase: str) -> int | None:
    idx = None
    for i, m in enumerate(messages):
        if isinstance(m, AssistantMessage) and m.content and phrase in m.content:
            idx = i
    return idx


def _confirmed_after(messages: list[Message], index: int) -> bool | None:
    """True/False for the first user answer after ``index``; None if none yet."""
    for i, text in _user_texts(messages):
        if i > index:
            return bool(YES.search(text))
    return None


def _ids(ids: list[str]) -> str:
    return ids[0] if len(ids) == 1 else ", ".join(ids[:-1]) + f" and {ids[-1]}"


def _cabin(text: str) -> str | None:
    m = CABIN.search(text)
    return m.group(1).lower().replace(" ", "_") if m else None


def routing_rules(prompt: str) -> list[tuple[list[str], str]]:
    """Rules from the prompt's ``## Routing`` section, in order."""
    rules: list[tuple[list[str], str]] = []
    in_section = False
    for line in prompt.splitlines():
        if line.startswith("#"):
            in_section = line.lstrip("#").strip().lower() == "routing"
            continue
        if in_section:
            m = RULE.match(line)
            if m:
                keywords = [k.strip().lower() for k in m.group(1).split(",") if k.strip()]
                rules.append((keywords, m.group(2)))
    return rules


def route(rules: list[tuple[list[str], str]], messages: list[Message]) -> tuple[str, str] | None:
    """(target tool, keyword) for the newest user message that matches any rule."""
    for _, text in reversed(_user_texts(messages)):
        low = text.lower()
        for keywords, target in rules:
            for kw in keywords:
                if kw in low:
                    return target, kw
    return None


# ---- building replies --------------------------------------------------------

class _Reply:
    def __init__(self, messages: list[Message]):
        n = sum(len(m.tool_calls or []) for m in messages if isinstance(m, AssistantMessage))
        self._next_id = n

    def call(self, name: str, **arguments: Any) -> AssistantMessage:
        self._next_id += 1
        return AssistantMessage(role="assistant", content=None, cost=0.0,
                                tool_calls=[ToolCall(id=f"scripted_{self._next_id}", name=name, arguments=arguments)])

    @staticmethod
    def say(text: str) -> AssistantMessage:
        return AssistantMessage(role="assistant", content=text, cost=0.0)


@dataclass(frozen=True)
class Done:
    """A flow has nothing left to do; ``text`` tells the customer what happened."""

    text: str


Step = AssistantMessage | Done


def _confirm(messages: list[Message], r: _Reply, question: str, act: Callable[[], AssistantMessage],
             declined: str, intro: str = "") -> Step:
    """Ask ``question`` once, then act on yes, stop on no, or ask again."""
    asked = _asked_at(messages, question)
    if asked is None:
        return r.say(f"{intro}{question} {ASK}")
    answer = _confirmed_after(messages, asked)
    if answer:
        return act()
    if answer is False:
        return Done(declined)
    return r.say(f"{question} {ASK}")


# ---- flows ---------------------------------------------------------------------

CANCEL = re.compile(r"\bcancel", re.I)


def _flow_cancel(messages: list[Message], r: _Reply) -> Step:
    """Cancel every reservation named in a message that asks to cancel, in order."""
    rids: list[str] = []
    for _, text in _user_texts(messages):
        if CANCEL.search(text):
            rids += [rid for rid in _reservation_ids(text) if rid not in rids]
    if not rids:
        return r.say("Please share your user id and the reservation id you want to cancel.")
    pending = [rid for rid in rids if not _result(messages, "cancel_reservation", reservation_id=rid)]
    noun = "Reservation" if len(rids) == 1 else "Reservations"
    if not pending:
        return Done(f"{noun} {_ids(rids)} {'is' if len(rids) == 1 else 'are'} cancelled. "
                    "The refund goes back to the original payment methods.")
    for rid in pending:
        if not _result(messages, "get_reservation_details", reservation_id=rid):
            return r.call("get_reservation_details", reservation_id=rid)
    question = f"Do you want me to cancel {noun.lower()} {_ids(rids)}?"
    return _confirm(messages, r, question, lambda: r.call("cancel_reservation", reservation_id=pending[0]),
                    f"Understood. {noun} {_ids(rids)} {'stays as it is' if len(rids) == 1 else 'stay as they are'}.",
                    intro=f"I found {noun.lower()} {_ids(rids)}. ")


CHANGE_FLIGHTS = re.compile(r"\bchange my flights?\b", re.I)


def _flow_change_flights(messages: list[Message], r: _Reply) -> Step:
    text = _request(messages, CHANGE_FLIGHTS) or ""
    ids = _reservation_ids(text)
    cabin, flights = _cabin(text), FLIGHT_ON.findall(text)
    if not ids or not cabin or not flights:
        return r.say("Please give me the reservation id, the cabin and each new flight number with its date.")
    res = ids[0]
    listed = ", ".join(f"{n} on {d}" for n, d in flights)
    if _result(messages, "update_reservation_flights", reservation_id=res):
        return Done(f"Reservation {res} now has {cabin} flights {listed}.")
    if not _result(messages, "get_reservation_details", reservation_id=res):
        return r.call("get_reservation_details", reservation_id=res)
    payment = _last(PAYMENT, messages)
    if not payment:
        return r.say("Which payment method should I use for any difference in price? Please give its id.")
    question = f"Do you want me to change reservation {res} to {cabin} flights {listed}, using {payment}?"
    return _confirm(messages, r, question, lambda: r.call(
        "update_reservation_flights", reservation_id=res, cabin=cabin,
        flights=[{"flight_number": n, "date": d} for n, d in flights], payment_id=payment),
        f"Understood. Reservation {res} stays as it is.")


BOOK = re.compile(r"\bbook\b", re.I)


def _flow_book(messages: list[Message], r: _Reply) -> Step:
    text = _request(messages, BOOK) or ""
    user_id = _last(USER_ID, messages)
    trip, kind, cabin = TRIP.search(text), FLIGHT_TYPE.search(text), _cabin(text)
    legs, people = LEG.findall(text), TRAVELLER.findall(text)
    if not (user_id and trip and kind and cabin and legs and people):
        return r.say("Please give me your user id, the trip type, cabin, each flight with its route and date, "
                     "and each traveller's name and date of birth.")
    done = _result(messages, "book_reservation", user_id=user_id)
    if done:
        number = json.loads(done.content or "{}").get("reservation_id", "")
        return Done(f"Your new reservation {number} is booked.")
    prices = []
    for number, origin, destination, date in legs:
        found = _result(messages, "search_direct_flight", origin=origin, destination=destination, date=date)
        if not found:
            return r.call("search_direct_flight", origin=origin, destination=destination, date=date)
        offer = next((f for f in json.loads(found.content or "[]") if f.get("flight_number") == number), None)
        if offer is None or cabin not in (offer.get("prices") or {}):
            return r.say(f"I could not find {cabin} seats on flight {number} on {date}.")
        prices.append(offer["prices"][cabin])
    payment = _last(PAYMENT, messages)
    if not payment:
        return r.say("How would you like to pay? Please give the payment method id.")
    bags = BOOK_BAGS.search(text)
    paid = PAID_BAGS.search(text)
    total_bags, paid_bags = int(bags.group(1)) if bags else 0, int(paid.group(1)) if paid else 0
    insured = INSURANCE.search(text)
    insurance = "yes" if insured and insured.group(1) == "with" else "no"
    amount = sum(prices) * len(people) + BAG_FEE * paid_bags + (INSURANCE_FEE * len(people) if insurance == "yes" else 0)
    flight_type = kind.group(1).lower().replace("-", "_").replace(" ", "_")
    flights = ", ".join(f"{n} on {d}" for n, _, _, d in legs)
    names = _ids([f"{first} {last}" for first, last, _ in people])
    question = (f"Do you want me to book a {flight_type} {cabin} trip from {trip.group(1)} to {trip.group(2)} "
                f"on {flights} for {names}, for ${amount} paid with {payment}?")
    return _confirm(messages, r, question, lambda: r.call(
        "book_reservation", user_id=user_id, origin=trip.group(1), destination=trip.group(2),
        flight_type=flight_type, cabin=cabin, flights=[{"flight_number": n, "date": d} for n, _, _, d in legs],
        passengers=[{"first_name": f, "last_name": la, "dob": dob} for f, la, dob in people],
        payment_methods=[{"payment_id": payment, "amount": amount}], total_baggages=total_bags,
        nonfree_baggages=paid_bags, insurance=insurance), "Understood. I have not booked anything.")


RENAME_TRIGGER = re.compile(r"\bpassenger|\bname\b", re.I)


def _flow_rename(messages: list[Message], r: _Reply) -> Step:
    res = _last_reservation_id(messages)
    names = None
    for _, text in _user_texts(messages):
        names = RENAME.search(text) or names
    if not res or not names:
        return r.say("Please give me the reservation id and the passenger's current and new name.")
    old_first, old_last, new_first, new_last, new_dob = names.groups()
    if _result(messages, "update_reservation_passengers", reservation_id=res):
        return Done(f"The passenger is now {new_first} {new_last} on reservation {res}.")
    details = _result(messages, "get_reservation_details", reservation_id=res)
    if not details:
        return r.call("get_reservation_details", reservation_id=res)
    passengers = json.loads(details.content or "{}").get("passengers", [])
    if not any(p.get("first_name") == old_first and p.get("last_name") == old_last for p in passengers):
        return r.say(f"I could not find passenger {old_first} {old_last} on reservation {res}.")
    question = f"Do you want me to change passenger {old_first} {old_last} to {new_first} {new_last} on reservation {res}?"
    updated = [
        {"first_name": new_first, "last_name": new_last, "dob": new_dob or p["dob"]}
        if p.get("first_name") == old_first and p.get("last_name") == old_last
        else {"first_name": p["first_name"], "last_name": p["last_name"], "dob": p["dob"]}
        for p in passengers
    ]
    return _confirm(messages, r, question,
                    lambda: r.call("update_reservation_passengers", reservation_id=res, passengers=updated),
                    f"Understood. Reservation {res} stays as it is.")


def _flow_baggage(messages: list[Message], r: _Reply) -> Step:
    text = _request(messages, TOTAL_BAGS) or ""
    ids, total = _reservation_ids(text), TOTAL_BAGS.search(text)
    if not ids or not total:
        return r.say("Please give me the reservation id and how many checked bags you want in total.")
    res, count = ids[0], int(total.group(1))
    paid = PAID_BAGS.search(text)
    paid_count = int(paid.group(1)) if paid else 0
    if _result(messages, "update_reservation_baggages", reservation_id=res):
        return Done(f"Reservation {res} now has {count} checked bags.")
    if not _result(messages, "get_reservation_details", reservation_id=res):
        return r.call("get_reservation_details", reservation_id=res)
    payment = _last(PAYMENT, messages)
    if not payment:
        return r.say("Which payment method should I use for any bag fees? Please give its id.")
    question = f"Do you want me to set reservation {res} to {count} checked bags ({paid_count} paid), using {payment}?"
    return _confirm(messages, r, question, lambda: r.call(
        "update_reservation_baggages", reservation_id=res, total_baggages=count, nonfree_baggages=paid_count,
        payment_id=payment), f"Understood. Reservation {res} stays as it is.")


@dataclass(frozen=True)
class Flow:
    name: str
    trigger: re.Pattern
    tools: frozenset[str]
    step: Callable[[list[Message], _Reply], Step]


# In the order a request's parts are done.
FLOWS: tuple[Flow, ...] = (
    Flow("cancel", CANCEL, frozenset({"get_reservation_details", "cancel_reservation"}), _flow_cancel),
    Flow("change_flights", CHANGE_FLIGHTS, frozenset({"get_reservation_details", "update_reservation_flights"}),
         _flow_change_flights),
    Flow("book", BOOK, frozenset({"search_direct_flight", "book_reservation"}), _flow_book),
    Flow("rename", RENAME_TRIGGER, frozenset({"get_reservation_details", "update_reservation_passengers"}),
         _flow_rename),
    Flow("baggage", TOTAL_BAGS, frozenset({"get_reservation_details", "update_reservation_baggages"}),
         _flow_baggage),
)


def scripted_responder(*, desk: "AirlineDesk", agent_id: str, messages: list[Message],
                       tools: list["DeskTool"]) -> AssistantMessage:
    r = _Reply(messages)
    names = {t.name: t for t in tools}
    words = " ".join(text for _, text in _user_texts(messages))
    triggered = [f for f in FLOWS if f.trigger.search(words)]

    pending: list[Flow] = []
    finished: list[str] = []
    for flow in triggered:
        own = flow.tools <= set(names)
        out = flow.step(messages, r if own else _Reply(messages))
        if isinstance(out, Done):
            finished.append(out.text)
        elif own:
            return out
        else:
            pending.append(flow)

    rules = routing_rules(desk.config.prompts[agent_id])
    if rules and (pending or not triggered):
        hit = route(rules, messages)
        if hit is None:
            return r.say(CLARIFY)
        target, keyword = hit
        if target in names:
            tool = names[target]
            if tool.is_handoff:
                return r.call(target, reason=f"routing rule matched '{keyword}'")
            params = tool.openai_schema["function"].get("parameters", {}).get("required", [])
            latest = _user_texts(messages)[-1][1]
            return r.call(target, **{p: latest for p in params})
        return r.say(CANNOT)

    back = desk.roster.handoff_tool(desk.roster.entry)
    if pending:
        flow = pending[0]
        for tool in tools:
            if tool.is_handoff and flow.tools <= set(desk.roster.agents[tool.handoff_target].tools):
                return r.call(tool.name, reason=f"the {flow.name} part needs the {desk.roster.agents[tool.handoff_target].title}")
        if back in names:
            return r.call(back, reason="This request needs tools I do not have.")
        return r.say(CANNOT)
    if finished:
        return r.say(" ".join(finished))
    if back in names:
        return r.call(back, reason="This request needs tools I do not have.")
    return r.say(CANNOT)
