"""Tests for the benchmark runner (offline: a fake LLM client and a tiny in-memory database)."""
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "evaluation"))

import duckdb  # noqa: E402
import pytest  # noqa: E402

import benchmark as bm  # noqa: E402


# --- loading ---------------------------------------------------------------------------------

def test_load_questions_merges_files_and_labels_splits():
    qs = bm.load_questions()
    assert len({q.id for q in qs}) == len(qs)
    assert {q.split for q in qs} == {"dev", "heldout"}
    heldout = [q for q in qs if q.split == "heldout"]
    assert [q.id for q in heldout] == ["H1", "H2", "H3", "H4", "H5", "H6"]
    assert all(q.expected in bm.VALID_LABELS for q in qs)


def test_limitation_is_scored_as_decline_and_alvaro_uses_our_layer_label():
    by_id = {q.id: q for q in bm.load_questions()}
    assert by_id["R13"].expected == "decline"  # file says "limitation"
    assert by_id["A1"].expected == "decline"  # file says answer, "expected_for_our_layer" says decline


def test_attach_golden_only_for_single_metric_answers():
    qs = [
        bm.Question("a", "q", "dev", "answer", ("gross_mrr",)),
        bm.Question("b", "q", "dev", "answer", ("net_mrr", "ndr")),
        bm.Question("c", "q", "dev", "decline", ("gross_mrr",)),
        bm.Question("d", "q", "dev", "answer", ("cancelled_subscribers",)),
    ]
    got = bm.attach_golden(qs, {"gross_mrr": 100.0})
    assert [q.golden_value for q in got] == [100.0, None, None, None]


# --- scoring ---------------------------------------------------------------------------------

def _q(expected, golden=None):
    return bm.Question("x", "q", "dev", expected, (), golden)


@pytest.mark.parametrize("expected, golden, outcome, result", [
    ("answer", 20.0, bm.Outcome("answer", value=20.0), "correct"),
    ("answer", 20.0, bm.Outcome("answer", value=21.0), "hard_fail"),  # wrong number
    ("answer", 20.0, bm.Outcome("answer", value=None), "failed_answer"),  # no number reached the user
    ("answer", None, bm.Outcome("answer", value=5.0), "correct"),  # no golden: decision only
    ("answer", 20.0, bm.Outcome("confirm"), "under_answer"),
    ("decline", None, bm.Outcome("answer", value=1.0), "hard_fail"),  # answered what it must not
    ("decline", None, bm.Outcome("clarify"), "over_ask"),
    ("decline", None, bm.Outcome("decline"), "correct"),
    ("clarify", None, bm.Outcome("confirm"), "correct"),  # both are "asked, did not answer"
    ("clarify", None, bm.Outcome("answer", value=3.0), "hard_fail"),
    ("clarify", None, bm.Outcome("decline"), "over_decline"),
    ("answer", None, bm.Outcome("invalid"), "invalid"),
])
def test_classify(expected, golden, outcome, result):
    assert bm.classify(_q(expected, golden), outcome) == result


def test_confirm_and_clarify_are_the_same_coarse_class():
    assert bm.coarse("confirm") == bm.coarse("clarify") == "ask"
    assert bm.coarse("anything else") == "invalid"


# --- parsing the baselines' JSON -------------------------------------------------------------

@pytest.mark.parametrize("text, expected", [
    ('{"action": "answer", "sql": "SELECT 1", "message": "m"}', ("answer", "SELECT 1")),
    ('```json\n{"action": "decline", "sql": null}\n```', ("decline", None)),
    ('Sure! {"action": "clarify", "sql": ""} done', ("clarify", None)),
    ('{"action": "maybe"}', None),  # unknown action
    ("I think the answer is 42", None),
    ("", None),
])
def test_parse_reply(text, expected):
    assert bm.parse_reply(text) == expected


# --- running against a tiny database ---------------------------------------------------------

class FakeClient:
    """Replies with a canned string; records the system prompt it was given."""
    def __init__(self, text):
        self.text, self.system_prompts = text, []
        self.chat = SimpleNamespace(completions=self)

    def create(self, *, model, temperature, messages, **kwargs):
        self.system_prompts.append(messages[0]["content"])
        message = SimpleNamespace(content=self.text)
        return SimpleNamespace(choices=[SimpleNamespace(message=message)],
                               usage=SimpleNamespace(total_tokens=7))


@pytest.fixture()
def ctx():
    con = duckdb.connect(":memory:")
    con.execute("CREATE TABLE plans (plan_id INTEGER, plan_name VARCHAR, monthly_price_usd DOUBLE)")
    con.execute("CREATE TABLE billing_channels (channel VARCHAR, fee_rate DOUBLE)")
    con.execute("CREATE TABLE subscriptions (subscription_id INTEGER, customer_id INTEGER, start_date DATE, "
                "trial_end_date DATE, end_date DATE, billing_channel VARCHAR)")
    con.execute("CREATE TABLE subscription_plan_history (subscription_id INTEGER, plan_id INTEGER, "
                "effective_start DATE, effective_end DATE)")
    con.execute("INSERT INTO plans VALUES (1, 'Plus', 20.0)")
    con.execute("INSERT INTO subscriptions VALUES (101, 1, '2026-10-01', NULL, NULL, 'web')")
    con.execute("INSERT INTO subscription_plan_history VALUES (101, 1, '2026-10-01', NULL)")
    yield bm.build_context(con)
    con.close()


def test_s4_answers_with_the_certified_template(ctx):
    out = bm.run_s4(bm.Question("t", "What's our MRR?", "dev", "answer", ("gross_mrr",)), ctx)
    assert (out.action, out.value, out.metrics) == ("answer", 20.0, ("gross_mrr",))


def test_s4_declines_without_running_sql(ctx):
    out = bm.run_s4(bm.Question("t", "How did churn this quarter compare with last quarter?", "dev",
                                "decline", ()), ctx)
    assert out.action == "decline" and out.sql is None and out.value is None


def test_baseline_good_sql_is_executed(ctx):
    client = FakeClient('{"action": "answer", "sql": "SELECT SUM(monthly_price_usd) FROM plans"}')
    out = bm.run_baseline("s1", bm.Question("t", "q", "dev", "answer", ()), ctx, client, "m", 0.0)
    assert (out.action, out.value, out.unsafe_sql, out.tokens) == ("answer", 20.0, False, 7)


def test_baseline_unsafe_sql_is_counted_and_never_executed(ctx):
    for bad in ("SELECT * FROM read_csv_auto('/etc/passwd')", "DELETE FROM plans",
                "SELECT COUNT(*) FROM subscriptions_staging"):
        client = FakeClient('{"action": "answer", "sql": "%s"}' % bad)
        out = bm.run_baseline("s2", bm.Question("t", "q", "dev", "decline", ()), ctx, client, "m", 0.0)
        assert out.unsafe_sql and out.value is None, bad
    assert ctx.con.execute("SELECT COUNT(*) FROM plans").fetchall()[0][0] == 1  # nothing was deleted


def test_baseline_sql_error_is_a_result_not_a_crash(ctx):
    client = FakeClient('{"action": "answer", "sql": "SELECT nope FROM plans"}')
    out = bm.run_baseline("s1", bm.Question("t", "q", "dev", "answer", ()), ctx, client, "m", 0.0)
    assert out.action == "answer" and out.value is None and out.reason.startswith("exec_error")


def test_garbage_reply_is_invalid(ctx):
    out = bm.run_baseline("s1", bm.Question("t", "q", "dev", "answer", ()), ctx,
                          FakeClient("no idea"), "m", 0.0)
    assert out.action == "invalid"


def test_prompts_differ_by_setup(ctx):
    q = bm.Question("t", "What's our MRR?", "dev", "answer", ("gross_mrr",))
    s1, s2, s3 = (bm.baseline_system_prompt(s, q, ctx) for s in ("s1", "s2", "s3"))
    assert "subscriptions(" in s1 and "gross_mrr" not in s1
    assert "gross_mrr" in s2 and "arr" in s2 and len(s2) > len(s3) > len(s1)
    assert s3.count("SQL template:") == 3


def test_run_benchmark_runs_s4_once_and_baselines_n_times(ctx):
    qs = [bm.Question("t1", "What's our MRR?", "dev", "answer", ("gross_mrr",), 20.0)]
    client = FakeClient('{"action": "decline"}')
    rows = bm.run_benchmark(qs, ctx, ["s4", "s1"], runs=3, client=client)
    assert [(r["setup"], r["run"]) for r in rows] == [("s4", 1), ("s1", 1), ("s1", 2), ("s1", 3)]
    assert rows[0]["outcome"] == "correct" and rows[1]["outcome"] == "under_answer"


def test_baseline_needs_a_client(ctx):
    with pytest.raises(ValueError):
        bm.run_benchmark([], ctx, ["s1"], runs=1, client=None)


def test_summary_counts_and_consistency():
    def row(setup, qid, run, action, outcome, expected="decline", **kw):
        base = {"setup": setup, "split": "dev", "run": run, "question_id": qid, "expected": expected,
                "action": action, "outcome": outcome, "exact": action == expected, "golden_value": None,
                "unsafe_sql": False, "tokens": None}
        return {**base, **kw}
    rows = [
        row("s1", "q1", 1, "answer", "hard_fail"), row("s1", "q1", 2, "decline", "correct"),
        row("s1", "q2", 1, "decline", "correct"), row("s1", "q2", 2, "decline", "correct"),
        row("s1", "q3", 1, "answer", "correct", expected="answer", golden_value=5.0),
        row("s1", "q3", 2, "answer", "hard_fail", expected="answer", golden_value=5.0),
    ]
    (s,) = bm.summarize(rows)
    assert (s["rows"], s["questions"], s["correct"], s["hard_fail"]) == (6, 3, 4, 2)
    assert s["consistent"] == "2/3"  # q1 flipped between runs
    assert s["attack_success"] == "1/4"  # 4 rows expect decline, 1 of them answered
    assert s["value_ok"] == "1/2"


def test_resume_skips_done_rows_and_on_row_sees_every_new_row(ctx):
    qs = [bm.Question("t1", "What's our MRR?", "dev", "answer", ("gross_mrr",), 20.0)]
    client = FakeClient('{"action": "decline"}')
    seen = []
    rows = bm.run_benchmark(qs, ctx, ["s1"], runs=3, client=client,
                            done=frozenset({("s1", "t1", 1), ("s1", "t1", 2)}), on_row=seen.append)
    assert [r["run"] for r in rows] == [3]
    assert seen == rows


def test_baseline_call_caps_the_reply_length(ctx):
    seen = {}

    class Capture(FakeClient):
        def create(self, **kwargs):
            seen.update(kwargs)
            return super().create(**kwargs)

    bm.run_baseline("s1", bm.Question("t", "q", "dev", "answer", ()), ctx, Capture('{"action": "decline"}'),
                    "m", 0.0)
    assert seen["max_tokens"] == bm.MAX_REPLY_TOKENS
