"""Guard: the fixtures are the spec's blocks, unaltered."""
import hashlib

from conftest import FIXTURES, load_json

# SHA-256 of each fixture, taken when it matched the assignment's text byte for byte.
FIXTURE_SHA256 = {
    "spec_data.sql": "3a6a87745e2fe12f2ccea848962cc8a1221a306807bd74ae17b9c115a89c4f89",
    "semantic_model.json": "faf6f955a0a417f82d4bd7b62600b249168943e4341682ed87abad8072bfe883",
    "contract_a.json": "3f278bb02aead79a46012d00cc481f87cdc0cf46d411646fd02ddd216ac44107",
    "contract_b.json": "748469ea8cf79b9893193a95021c11fde2e46965ba294cf315f6617b514cbecf",
    "contract_c.json": "df48394312dbc30c2e813b49e77b3ae03c1276fad9f566ca9d8a9e1c0b2a3dae",
}


def test_fixture_files_match_pinned_sha256():
    assert sorted(p.name for p in FIXTURES.iterdir()) == sorted(FIXTURE_SHA256)
    for name, digest in FIXTURE_SHA256.items():
        assert hashlib.sha256((FIXTURES / name).read_bytes()).hexdigest() == digest, f"{name} was edited"


def test_semantic_model_key_values():
    model = load_json("semantic_model.json")
    assert [d["name"] for d in model["datasets"]] == ["fact_sales", "dim_store", "dim_calendar"]
    assert [(r["from"], r["from_column"], r["to"], r["to_column"], r["cardinality"]) for r in model["relationships"]] == [
        ("fact_sales", "store_id", "dim_store", "store_id", "many_to_one"),
        ("fact_sales", "order_date", "dim_calendar", "date", "many_to_one"),
    ]
    assert [(m["name"], m["agg"], m["expression"], m["model"], m["measure_class"]) for m in model["metrics"]] == [
        ("total_revenue", "sum", "revenue", "fact_sales", "additive"),
        ("order_count", "count_distinct", "order_id", "fact_sales", "distinct_count"),
    ]
    assert [(d["name"], d["model"]) for d in model["dimensions"]] == [
        ("region", "dim_store"), ("channel", "fact_sales"), ("fiscal_year", "dim_calendar"),
    ]


def test_contract_key_values():
    a = load_json("contract_a.json")
    assert a["metrics"] == [
        {"name": "total_revenue", "as": "online_rev",
         "filters": [{"field": "channel", "op": "=", "value": "Online", "model": "fact_sales"}]},
        {"name": "total_revenue"},
    ]
    assert a["group_by"] == []
    # 2026 is a JSON number here, unlike B's string periods.
    assert a["filters"] == [{"field": "fiscal_year", "op": "=", "value": 2026, "model": "dim_calendar"}]

    b = load_json("contract_b.json")
    assert b == {
        "metrics": [{"name": "total_revenue"}],
        "group_by": ["region"],
        "compare": {"dimension": "fiscal_year", "periods": ["2025", "2026"], "primary": "2026",
                    "outputs": ["values", "delta", "pct_change"]},
        "totals": "grand",
    }

    c = load_json("contract_c.json")
    assert c == {"metrics": [{"name": "order_count"}], "group_by": ["region"], "totals": "grand"}


def test_spec_data_loads_with_expected_shape(spec_db):
    count = lambda sql: spec_db.execute(sql).fetchone()[0]  # noqa: E731
    assert count("SELECT COUNT(*) FROM dim_store") == 4
    assert count("SELECT COUNT(*) FROM dim_calendar") == 8
    assert count("SELECT COUNT(*) FROM fact_sales") == 9
    assert count("SELECT SUM(revenue) FROM fact_sales") == 1160
    assert count("SELECT COUNT(DISTINCT order_id) FROM fact_sales") == 8
