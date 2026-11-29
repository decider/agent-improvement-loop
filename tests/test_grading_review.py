import json

import pytest

from improveloop.checks import CheckResult
from improveloop.grading import (
    InvariantGrader, OutcomeGrader, OutputGrader, Violation, build_review, current_checks, grade_runs,
    output_status, summarize, write_review_packet,
)
from improveloop.records import AgentInfo, Event, StopReason, snapshot
from improveloop.store import Store
from improveloop.study import evidence_class, exposures
from test_interfaces import record
from test_study_support import HELD, S1, make_record

REPLY = (Event(seq=0, actor="user", kind="message", content="Book me a seat."),
         Event(seq=1, actor="triage", kind="message", content="Booked seat 12A.", data={"to": "user"}))
output = OutputGrader()


# -- output classification

@pytest.mark.parametrize("over,status", [
    ({"events": REPLY}, "usable"),
    ({"events": REPLY[:1] + (Event(seq=1, actor="triage", kind="message", content="  "),)}, "unusable"),
    ({"events": REPLY[:1] + (Event(seq=1, actor="triage", kind="tool_call"),)}, "unusable"),
    ({"events": REPLY[:1] + (Event(seq=1, actor="triage", kind="tool_call"),),
      "evidence_complete": False, "missing_evidence": ("events",)}, "unknown"),
    ({"events": (), "stop_reason": StopReason.refused_before_start}, "not_attempted"),
    ({"events": REPLY[:1]}, "not_attempted"),
    ({"events": REPLY[:1], "evidence_complete": False, "missing_evidence": ("events",)}, "unknown"),
])
def test_output_classes(over, status):
    assert output_status(output.grade(record(**over))) == status


def test_output_is_never_repaired():
    rec = record(events=REPLY)
    before = rec.model_dump_json()
    OutputGrader(usable=lambda text: text.startswith("{")).grade(rec)
    assert rec.model_dump_json() == before
    assert output_status(OutputGrader(usable=lambda t: None).grade(rec)) == "unknown"
    assert output_status(None) == "unknown"


def test_behaviour_rate_over_usable_beside_yield():
    def checks(status, behaviour):
        out = {"output": CheckResult(run_id="r", record_sha256="0" * 64, check="output", kind="diagnostic",
                                     result="pass", evaluator_version="e", reason=f"{status}: x")}
        if behaviour:
            out["polite"] = out["output"].model_copy(update={"check": "polite", "result": behaviour})
        return out

    rows = [checks("usable", "pass"), checks("usable", "fail"), checks("usable", "pass"), checks("usable", None),
            checks("unusable", "fail"), checks("not_attempted", None), checks("unknown", "pass")]
    s = summarize("polite", rows)
    assert (s.usable_pass, s.usable_fail, s.usable_inconclusive) == (2, 1, 1)
    assert s.behaviour_rate == pytest.approx(2 / 3)
    assert s.yield_rate == pytest.approx(4 / 5)
    assert s.output == {"usable": 4, "unusable": 1, "not_attempted": 1, "unknown": 1} and s.runs == 7


# -- review packet

def seeded(tmp_path):
    s = Store(tmp_path / "store")
    s.put_record(record(run_id="ok", events=REPLY))
    s.put_record(record(run_id="cut", events=REPLY, stop_reason=StopReason.step_limit,
                        end_state=snapshot({"booked": False})))
    s.put_record(record(run_id="bad", agents=(AgentInfo(agent_id="triage", role="triage"),),
                        events=REPLY + (Event(seq=2, actor="triage", kind="tool_call", content="refund 50",
                                              data={"name": "refund"}),)))
    graders = [OutcomeGrader("booked", lambda st: st.get("booked")),
               InvariantGrader("no_refund", lambda r: [Violation("refund", e.seq) for e in r.events
                                                         if e.data.get("name") == "refund"]),
               output]
    grade_runs(s, ["ok", "cut", "bad"], graders)
    s.add_check(CheckResult(run_id="ok", record_sha256="1" * 64, check="booked", kind="outcome", result="fail",
                            evaluator_version="old"))
    return s


def test_review_packet_groups_and_coverage(tmp_path):
    s = seeded(tmp_path)
    jpath, mpath = write_review_packet(s, ["ok", "cut", "bad", "lost"], tmp_path / "pkt")
    pkt = json.loads(jpath.read_text())
    cov = pkt["coverage"]
    assert cov["runs_requested"] == 4 and cov["records_unavailable"] == 1 and cov["records_available"] == 3
    assert cov["outcome_censored"] == 1 and cov["stale_checks"] == 1
    assert cov["outcome_unknown"] == 0 and cov["evidence_incomplete"] == 0  # zeros stay visible
    assert cov["checks"]["booked"] == {"pass": 2, "fail": 0, "inconclusive": 1, "missing": 0}
    groups = {(g["check"], g["result"]): g for g in pkt["groups"]}
    assert groups[("no_refund", "fail")]["evidence"][0] == {
        "run_id": "bad", "event_seqs": [2], "quote": "refund 50", "reason": "refund"}
    assert "cause" in pkt["note"] and "regraded" in pkt["note"]
    lost = next(r for r in pkt["runs"] if r["run_id"] == "lost")
    assert lost["record"] == "unavailable"
    ok = next(r for r in pkt["runs"] if r["run_id"] == "ok")
    assert ok["transcript"][1] == {"seq": 1, "actor": "triage", "kind": "message", "to": "user", "text": "Booked seat 12A."}
    assert any(c["stale"] for c in ok["checks"])
    md = mpath.read_text()
    assert "Record unavailable." in md and "no_refund = fail" in md and "stale" in md


def test_review_packet_never_regrades(tmp_path):
    s = seeded(tmp_path)
    before = {r: (s.run_dir(r) / "checks.jsonl").read_bytes() for r in ("ok", "cut", "bad")}
    write_review_packet(s, ["ok", "cut", "bad"], tmp_path / "pkt")
    assert {r: (s.run_dir(r) / "checks.jsonl").read_bytes() for r in before} == before
    with pytest.raises(FileExistsError):
        write_review_packet(s, ["ok"], tmp_path / "pkt")


def test_review_packet_counts_missing_checks(tmp_path):
    s = seeded(tmp_path)
    s.put_record(record(run_id="fresh"))
    pkt = json.loads(write_review_packet(s, ["ok", "fresh"], tmp_path / "pkt")[0].read_text())
    assert pkt["coverage"]["runs_without_checks"] == 1
    assert pkt["coverage"]["checks"]["no_refund"]["missing"] == 1


def test_current_checks_ignore_stale_results(tmp_path):
    s = seeded(tmp_path)
    assert current_checks(s, "ok")["booked"].result == "pass"


def test_review_packet_logs_a_heldout_read(tmp_path):
    store = Store(tmp_path)
    store.put_record(make_record("held-run", scenario=HELD))
    store.put_record(make_record("dev-run", scenario=S1))
    build_review(store, ["held-run", "dev-run"], by="reviewer")
    [row] = exposures(store, HELD)
    assert (row["action"], row["run_ids"], row["by"]) == ("read", ["held-run"], "reviewer")
    assert exposures(store, S1) == [] and evidence_class(store, HELD, "held-run") == "development"
