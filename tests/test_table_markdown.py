"""A public table is independently checked, then replayed across three local peers."""
import json
from http.server import HTTPServer
from pathlib import Path
import threading
import urllib.error
import urllib.request

import pytest

from a2n_node.provider_check import check
from examples.table_markdown.agent import Handler, MAX_BYTES, MAX_ROWS, SKILL, convert

ROOT = Path(__file__).resolve().parents[1] / "examples/table_markdown"


def test_public_card_and_tsv_example_agree():
    card = json.loads((ROOT / "card.json").read_text(encoding="utf-8"))
    case = json.loads((ROOT / "check.json").read_text(encoding="utf-8"))
    skill, = card["skills"]
    assert skill["id"] == case["skill"] == SKILL
    assert set(skill["input_schema"]["required"]) == set(case["payload"])
    assert convert(case["payload"]) == case["expected"]


def test_csv_handles_quotes_blank_lines_leading_zeroes_and_unicode():
    source = '\ufeff\r\nSKU,商品,价格\r\n001,"笔, 黑色",8.50\r\n\r\n002,"Paper | A4",22.00\r\n'
    result = convert({"format": "csv", "text": source})
    assert result == {"columns": 3, "rows": 2, "markdown":
        "| SKU | 商品 | 价格 |\n| --- | --- | --- |\n| 001 | 笔, 黑色 | 8.50 |\n| 002 | Paper \\| A4 | 22.00 |"}


def test_literal_fields_and_newlines():
    out = convert({"format": "tsv", "text": 'id\tmemo\n1\t"one\nline"\n2\t<a>&[link](page)\n3\t\\|'})
    assert out["rows"] == 3
    assert out["markdown"].splitlines()[-3:] == [
        "| 1 | one<br>line |", r"| 2 | &lt;a&gt;&amp;\[link\](page) |", r"| 3 | \\\| |"]


@pytest.mark.parametrize("text,code", [
    ("", "TEXT_REQUIRED"), ("a,b", "DATA_ROW_REQUIRED"), ("a\nb", "HEADER_NEEDS"),
    ("x,X\n1,2", "HEADERS_MUST"), ("a,\n1,2", "HEADERS_MUST"),
    ("a,b\n1,2\n3", "COLUMN_COUNT_AT_LINE_3"),
    ("a,b\n1,2,3", "COLUMN_COUNT_AT_LINE_2"),
    ('a,b\n1,"oops', "INVALID_QUOTING"), ("a,b\n1,\u202e", "CONTROL_CHARACTER"),
    ("a,b\n1,\ud800", "INVALID_UNICODE"), ("a,b\n1," + "x"*513, "CELL_TOO_LONG"),
    ("a,b\n" + "1,2\n" * (MAX_ROWS + 1), "TOO_MANY_ROWS"),
    ("a,b\n" + "数"*(MAX_BYTES // 3), "TEXT_TOO_LARGE")
], ids=["empty", "no-data", "one-column", "duplicate", "absent", "too-few", "too-many", "quote",
        "control", "surrogate", "long-cell", "long-table", "oversize-utf8"])
def test_bad_row_cannot_silently_change_the_table(text, code):
    with pytest.raises(ValueError, match=code):
        convert({"format": "csv", "text": text})


@pytest.mark.parametrize("value", [None, [], {"uri": "file:///x"}, {"format": "csv", "text": "a,b\n1,2", "url": "x"},
                                   {"format": "json", "text": "a,b\n1,2"}, {"format": "csv", "text": 1}])
def test_inputs_are_only_inline_csv_or_tsv(value):
    with pytest.raises(ValueError):
        convert(value)


def test_trial_checks_delivery_card_and_exact_result_separately():
    from examples.table_markdown.trial import run
    case = json.loads((ROOT / "check.json").read_bytes())
    original = run(case["payload"], expected=case["expected"])
    assert original["card_verified"] and original["verified_delivery"] and original["expected_matched"]
    assert original["replay_reused"] and original["public_samples"] == original["executions"] == 1
    assert original["result"] == case["expected"]
    assert original["settlement"] == "NOT_REQUIRED" and original["commission_minor"] == 0
    entered = run({"format": "csv", "text": "编号,商品\n001,墨水\n"})
    assert entered["expected_matched"] is None
    assert entered["result"]["markdown"].endswith("| 001 | 墨水 |")


def test_reference_comparison_refuses_a_networked_machine(monkeypatch):
    from examples.table_markdown import compare
    monkeypatch.setattr(compare.sys, "platform", "linux")
    monkeypatch.setattr(compare.socket, "if_nameindex", lambda: [(1, "lo"), (2, "eth0")])
    with pytest.raises(RuntimeError, match="network-isolated"):
        compare.compare(reference=True)


def test_capacity_is_inclusive():
    out = convert({"format": "csv", "text": "a,b\n" + "1,2\n" * MAX_ROWS})
    assert out["rows"] == MAX_ROWS and out["markdown"].endswith("| 1 | 2 |")


@pytest.fixture
def tool():
    class Counting(Handler):
        calls = 0

        def do_POST(self):
            type(self).calls += 1
            super().do_POST()

    with HTTPServer(("127.0.0.1", 0), Counting) as srv:
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{srv.server_port}/invoke", Counting
        finally:
            srv.shutdown()
            thread.join(5)


def test_public_task_from_offline_preview_through_signed_delivery(tool):
    url, observed = tool
    case = ROOT / "check.json"
    assert check(case, url)["stage"] == "configuration_only" and observed.calls == 0
    result = check(case, url, execute=True)
    assert result["ok"] and result["expected_matched"] and result["verified_delivery"]
    assert result["nodes"] == 3 and result["introduction_depth"] >= 1
    assert result["replay_reused"] and result["executions"] == observed.calls == 1
    assert result["public_samples"] == 1 and result["settlement"] == "NOT_REQUIRED"
    assert "Folder" not in json.dumps(result) and url not in json.dumps(result)


def test_malformed_row_is_identified_without_echoing_input(tool):
    url, _ = tool
    data = {"skill": SKILL, "payload": {"format": "csv", "text": "code,n\n001,5\nsensitive"}}
    request = urllib.request.Request(url, data=json.dumps(data).encode(), headers={"Content-Type": "application/json"})
    with pytest.raises(urllib.error.HTTPError) as err:
        urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=5)
    assert err.value.code == 422
    assert json.load(err.value) == {"ok": False, "error": "COLUMN_COUNT_AT_LINE_3"}
