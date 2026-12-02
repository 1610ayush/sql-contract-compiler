"""`make demo` ends with refusals; the messages match README §4."""
import json
from pathlib import Path

from scripts.demo import refusals

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def test_demo_refusals_are_named_errors_with_their_messages():
    model = json.loads((FIXTURES / "semantic_model.json").read_text())
    contract_a = json.loads((FIXTURES / "contract_a.json").read_text())
    shown = [(error, message) for _, error, message in refusals(model, contract_a)]
    assert shown == [
        ("InvalidContract", "contract: unknown key 'filter' (allowed: compare, filters, group_by, metrics, totals)"),
        ("UnknownMetric", "metrics[0].name: unknown metric 'revenue'. Known metrics: order_count, total_revenue"),
        ("AmbiguousJoinPath", "filters[0].field: more than one join path from 'fact_sales' to 'dim_calendar' "
                              "(fact_sales.order_date -> dim_calendar.date; fact_sales.ship_date -> dim_calendar.date); "
                              "picking one would be a guess"),
    ]


def test_demo_refusals_do_not_change_the_inputs():
    model = json.loads((FIXTURES / "semantic_model.json").read_text())
    contract_a = json.loads((FIXTURES / "contract_a.json").read_text())
    before = json.dumps([model, contract_a], sort_keys=True)
    refusals(model, contract_a)
    assert json.dumps([model, contract_a], sort_keys=True) == before
