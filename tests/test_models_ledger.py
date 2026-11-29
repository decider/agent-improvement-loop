import pytest

from improveloop import ModelRoute, Usage
from improveloop.models import (CallUsage, ModelRefusal, Price, PriceTable, UsageLedger, generate, load_prices,
                                parse_prices, record_usage)


def scripted(text="ok", role="product.agent", usage=None, **opts):
    entry = {"text": text, **({"usage": usage} if usage else {})}
    return ModelRoute(role=role, transport="scripted", model="scripted-agent", options={"responses": [entry], **opts})


USER = [{"role": "user", "content": "hello there"}]


def test_every_call_and_refusal_appends_one_receipt(tmp_path):
    ledger = UsageLedger(tmp_path / "deep" / "usage.jsonl")
    generate(scripted(usage={"input_tokens": 3, "output_tokens": 2}), USER, ledger=ledger)
    generate(scripted(), USER, ledger=ledger)
    with pytest.raises(ModelRefusal):
        generate(scripted(input_limit=1), USER, ledger=ledger)
    rows = ledger.receipts()
    assert [r.status for r in rows] == ["ok", "ok", "refused"]
    assert all(r.role == "product.agent" and r.model_requested == "scripted-agent" for r in rows)
    assert len(ledger.path.read_text().splitlines()) == 3


def test_totals_report_known_sums_and_unknown_counts(tmp_path):
    ledger = UsageLedger(tmp_path / "usage.jsonl")
    generate(scripted(usage={"input_tokens": 3, "output_tokens": 2}), USER, ledger=ledger)
    generate(scripted(), USER, ledger=ledger)  # tokens unknown
    with pytest.raises(ModelRefusal):
        generate(scripted(input_limit=1), USER, ledger=ledger)  # a known zero
    t = ledger.totals()
    assert (t.receipts, t.ok, t.refused, t.errors) == (3, 2, 1, 0)
    assert t.metrics["calls"].known == 2 and t.metrics["calls"].unknown == 0
    assert t.metrics["input_tokens"].known == 3 and t.metrics["input_tokens"].unknown == 1
    assert t.metrics["cost_usd"].known == 0 and t.metrics["cost_usd"].unknown == 0
    assert ledger.totals(role="judge").receipts == 0


def test_record_usage_makes_run_record_rows_and_keeps_unknowns(tmp_path):
    ledger = UsageLedger(tmp_path / "usage.jsonl")
    generate(scripted(usage={"input_tokens": 3, "output_tokens": 2}), USER, ledger=ledger)
    generate(scripted(usage={"input_tokens": 4, "output_tokens": 1}), USER, ledger=ledger)
    generate(scripted(role="judge"), USER, ledger=ledger)
    rows = record_usage(ledger.receipts())
    assert all(isinstance(r, Usage) for r in rows)
    by_role = {r.role: r for r in rows}
    assert by_role["product.agent"].input_tokens == 7 and by_role["product.agent"].calls == 2
    assert by_role["judge"].input_tokens is None and by_role["judge"].cost_usd == 0.0


def test_price_math_and_unknowns():
    price = Price(input=2, output=10, cache_read=0.2)
    full = CallUsage(calls=1, input_tokens=1000, output_tokens=100, cache_read_tokens=500, cache_write_tokens=None)
    # No cache_write rate: writes cost the input rate, so an unknown write count does not matter.
    assert price.cost(full) == pytest.approx((1000 * 2 + 100 * 10 + 500 * (0.2 - 2)) / 1e6)
    assert price.cost(full.model_copy(update={"cache_read_tokens": None})) is None
    assert price.cost(full.model_copy(update={"output_tokens": None})) is None
    assert Price(input=0, output=0).cost(CallUsage(calls=1)) == 0.0
    assert price.cost(CallUsage.none_sent()) == 0.0


def test_price_table_lookup(tmp_path):
    path = tmp_path / "prices.yaml"
    path.write_text("version: 1\nmodels:\n  provider/model-a: {input: 1, output: 2}\n")
    table = load_prices(path)
    usage = CallUsage(calls=1, input_tokens=1_000_000, output_tokens=0)
    assert table.cost("provider/model-a", usage) == 1.0
    assert table.cost("model-a", usage) == 1.0       # unambiguous bare name
    assert table.cost("model-b", usage) is None      # unpriced
    assert table.cost(None, usage) is None
    ambiguous = PriceTable({"x/m": Price(input=1, output=1), "y/m": Price(input=2, output=1)})
    assert ambiguous.cost("m", usage) is None


def test_price_file_is_validated():
    with pytest.raises(ValueError):
        parse_prices({"version": 2, "models": {}})
    with pytest.raises(ValueError):
        parse_prices({"version": 1, "models": {"m": {"input": 1, "output": 1, "bogus": 1}}})
