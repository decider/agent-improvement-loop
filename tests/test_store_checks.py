import pytest

from improveloop.checks import CheckResult
from improveloop.families import family_of, same_family
from improveloop.store import IndexEntry, Store, WriteOnceError
from improveloop.records import ScenarioRef
from test_interfaces import record


def test_record_is_write_once(tmp_path):
    s = Store(tmp_path)
    r = record()
    s.put_record(r)
    s.put_record(r)  # same bytes: fine
    assert s.get_record("r1") == r
    with pytest.raises(WriteOnceError):
        s.put_record(record(seed=7))


def test_checks_and_index_append(tmp_path):
    s = Store(tmp_path)
    r = record()
    c = CheckResult(run_id="r1", record_sha256=r.record_sha256(), check="booked", kind="outcome",
                    result="pass", evaluator_version="e1")
    s.add_check(c); s.add_check(c)
    assert s.checks("r1") == [c, c]
    e = IndexEntry(run_id="r1", study_id="st", arm="control", scenario=ScenarioRef(id="s1", version=1), seed=0)
    s.add_index(e)
    assert s.index("st") == [e]


def test_design_is_write_once(tmp_path):
    s = Store(tmp_path)
    s.put_design("st", {"change": "x"})
    with pytest.raises(WriteOnceError):
        s.put_design("st", {"change": "y"})


@pytest.mark.parametrize("model,fam", [
    ("anthropic/claude-haiku-5-5", "anthropic"), ("openai/gpt-5-mini", "openai"),
    ("gemini/gemini-3-flash", "google"), ("ollama/llama3.2", "meta"), ("mystery-model", None), (None, None),
])
def test_family_of(model, fam):
    assert family_of(model) == fam


def test_same_family_unknown_is_none():
    assert same_family("claude-x", "anthropic/claude-y") is True
    assert same_family("claude-x", "gpt-5") is False
    assert same_family("claude-x", "mystery") is None
