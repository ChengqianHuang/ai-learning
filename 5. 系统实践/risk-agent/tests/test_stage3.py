"""阶段 3 的能力：按文号查、读片段、列缺口、提交候选事实、轨迹记录。

重点是边界：越界、路径穿越、证据不存在，都必须拒绝而不是给近似值。
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))

from rdflib import Literal, Namespace  # noqa: E402

from core.ontology import load_tbox  # noqa: E402
from core.tools import call_tool  # noqa: E402
from core.trace import Trace  # noqa: E402

RISK = Namespace("http://example.org/risk#")


class FakeRuntime:
    """只提供工具需要的最小接口，避免为了跑测试去加载整份图谱。"""

    def __init__(self, graph):
        from contextlib import nullcontext

        self.graph = graph
        self.retriever = None
        self.lock = nullcontext()


class Stage3Test(unittest.TestCase):
    def setUp(self):
        # 临时文件必须落在仓库内：读原文的工具会拒绝仓库外的路径。
        self.tmp = tempfile.TemporaryDirectory(dir=BASE / "data")
        self.doc = Path(self.tmp.name) / "doc.md"
        self.doc.write_text("# 决定书\n\n罚款金额人民币捌拾万元整。\n决定日期：2025-03-15\n", encoding="utf-8")
        graph = load_tbox()
        record = RISK["处罚_甲"]
        graph.add((record, RISK["公开文号"], Literal("金罚决字〔2025〕001号")))
        graph.add((record, RISK["涉及主体"], RISK["主体_甲"]))
        from rdflib import RDF

        graph.add((record, RDF.type, RISK["行政处罚"]))
        graph.add((record, RISK["记录名称"], Literal("处罚甲")))
        self.runtime = FakeRuntime(graph)

    def tearDown(self):
        self.tmp.cleanup()

    def test_find_by_reference_hits_graph(self):
        out = call_tool(self.runtime, "find_by_reference", {"reference": "金罚决字〔2025〕001号"})
        self.assertTrue(out["ok"])
        self.assertEqual(out["data"]["graph_hits"], 1)

    def test_find_by_reference_miss_is_empty_not_error(self):
        """查不到是正常结果，不是故障。模型要能据此判断「这份决定确实没收录」。"""
        out = call_tool(self.runtime, "find_by_reference", {"reference": "不存在的文号"})
        self.assertTrue(out["ok"])
        self.assertEqual(out["data"]["graph_hits"], 0)

    def test_read_excerpt_returns_context(self):
        out = call_tool(
            self.runtime, "read_excerpt", {"doc": str(self.doc), "line": 3, "span": 1}
        )
        self.assertTrue(out["ok"])
        texts = [row["text"] for row in out["data"]["lines"]]
        self.assertIn("罚款金额人民币捌拾万元整。", texts)

    def test_read_excerpt_rejects_out_of_range(self):
        out = call_tool(self.runtime, "read_excerpt", {"doc": str(self.doc), "line": 99})
        self.assertFalse(out["ok"])
        self.assertIn("取不到", out["error"])

    def test_read_excerpt_rejects_path_escape(self):
        """仓库外的文件不给读。定位能力不能变成任意文件读取。"""
        out = call_tool(self.runtime, "read_excerpt", {"doc": "/etc/hosts", "line": 1})
        self.assertFalse(out["ok"])
        self.assertIn("仓库内", out["error"])

    def test_submit_fact_reads_snippet_from_disk(self):
        """提交的片段必须来自原文，不能由调用方给。"""
        out = call_tool(
            self.runtime,
            "submit_fact",
            {
                "reference": "金罚决字〔2025〕001号",
                "subject": "主体甲",
                "amount": 600000,
                "decided_on": "2025-03-15",
                "evidence_doc": str(self.doc),
                "evidence_line": 3,
                "reason": "更正后金额",
            },
        )
        self.assertTrue(out["ok"])
        self.assertIn("捌拾万元", out["data"]["fact"]["evidence_snippet"])
        self.assertEqual(out["data"]["status"], "pending", "候选事实不能直接采纳")

    def test_unknown_tool_returns_error_not_crash(self):
        out = call_tool(self.runtime, "nope", {})
        self.assertFalse(out["ok"])

    def test_tool_internal_exception_does_not_raise(self):
        """工具内部抛异常要转成结构化错误，否则一次意外就终止整场调查。"""
        def boom(*args, **kwargs):
            raise LookupError("内部查不到")

        from core import tools as module

        original = module._dispatch
        module._dispatch = boom
        try:
            out = call_tool(self.runtime, "resolve_entity", {"keyword": "测试公司"})
        finally:
            module._dispatch = original
        self.assertFalse(out["ok"])
        self.assertIn("内部查不到", out["error"], "异常应被转成结构化错误，而不是抛出去")


class TraceTest(unittest.TestCase):
    def test_records_step_with_duration(self):
        trace = Trace(question="测试")
        with trace.timed(1, "find_by_reference", {"reference": "x"}) as step:
            step.ok = True
            step.summary = "返回 1 条"
        self.assertEqual(len(trace.steps), 1)
        self.assertEqual(trace.steps[0].tool, "find_by_reference")
        self.assertGreaterEqual(trace.steps[0].ms, 0)

    def test_saved_file_is_readable(self):
        trace = Trace(question="测试")
        with trace.timed(1, "read_excerpt", {"line": 3}) as step:
            step.ok = True
        with tempfile.TemporaryDirectory() as tmp:
            path = trace.save(Path(tmp) / "trace.json")
            data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["question"], "测试")
        self.assertEqual(len(data["steps"]), 1)
        self.assertEqual(data["tools"], ["read_excerpt"])

    def test_exception_recorded_as_failure(self):
        trace = Trace(question="测试")
        with self.assertRaises(RuntimeError):
            with trace.timed(1, "boom", {}) as step:
                raise RuntimeError("炸了")
        self.assertEqual(len(trace.steps), 1)
        self.assertFalse(trace.steps[0].ok)
        self.assertIn("RuntimeError", trace.steps[0].error)


if __name__ == "__main__":
    unittest.main()
