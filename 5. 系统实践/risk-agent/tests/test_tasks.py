"""任务与检查点。

重点是幂等：同一键写两次只留第一次。这条不成立的话，
重放就会把一次工具调用变成两笔业务结果。
"""
import sys
import tempfile
import unittest
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))

from core.tasks import TaskStore, make_key  # noqa: E402


class TaskStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=BASE / "data")
        self.store = TaskStore(Path(self.tmp.name) / "t.db")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_create_and_get(self):
        task_id = self.store.create("测试问题", "x.ttl")
        task = self.store.get(task_id)
        self.assertEqual(task["question"], "测试问题")
        self.assertEqual(task["status"], "running")

    def test_checkpoint_is_idempotent(self):
        """同一键写两次，第二次不覆盖。"""
        task_id = self.store.create("问题")
        first, key = self.store.checkpoint(task_id, "find_by_reference", {"r": "A"}, {"n": 1})
        second, key2 = self.store.checkpoint(task_id, "find_by_reference", {"r": "A"}, {"n": 2})
        self.assertTrue(first)
        self.assertFalse(second, "重复写入应被忽略")
        self.assertEqual(key, key2)
        self.assertEqual(self.store.committed(task_id, "find_by_reference", {"r": "A"})["n"], 1)

    def test_different_arguments_different_key(self):
        """参数变了就是新键。同一工具查不同文号是两次独立的调用。"""
        task_id = self.store.create("问题")
        self.store.checkpoint(task_id, "find_by_reference", {"r": "A"}, {"n": 1})
        self.store.checkpoint(task_id, "find_by_reference", {"r": "B"}, {"n": 2})
        self.assertEqual(len(self.store.resume_state(task_id)), 2)

    def test_key_order_insensitive(self):
        """参数顺序不该影响键。"""
        self.assertEqual(make_key("t", {"a": 1, "b": 2}), make_key("t", {"b": 2, "a": 1}))

    def test_committed_returns_none_when_absent(self):
        task_id = self.store.create("问题")
        self.assertIsNone(self.store.committed(task_id, "read_excerpt", {"line": 1}))

    def test_report_versions_append(self):
        """报告按版本追加，重跑不覆盖上一版。"""
        task_id = self.store.create("问题")
        first = self.store.add_report(task_id, "第一版")
        second = self.store.add_report(task_id, "第二版")
        self.assertEqual((first, second), (1, 2))
        reports = self.store.reports(task_id)
        self.assertEqual([r["markdown"] for r in reports], ["第一版", "第二版"])

    def test_unfinished_only_running(self):
        done = self.store.create("完成的任务")
        self.store.finish(done, "答案")
        pending = self.store.create("未完成的任务")
        pending_ids = [row["id"] for row in self.store.unfinished()]
        self.assertIn(pending, pending_ids)
        self.assertNotIn(done, pending_ids)

    def test_concurrent_access_is_safe(self):
        """工具是并行跑的，多线程同时查检查点不能炸。

        SQLite 连接不支持并发访问，不加锁会直接 InterfaceError。
        这个 bug 在一次案例里表现为「模型没有放弃」，实际是进程崩了。
        """
        from concurrent.futures import ThreadPoolExecutor

        task_id = self.store.create("问题")

        def worker(index):
            self.store.checkpoint(task_id, "tool", {"i": index}, {"i": index})
            return self.store.committed(task_id, "tool", {"i": index})

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(worker, range(20)))
        self.assertEqual(len(results), 20)
        self.assertTrue(all(item is not None for item in results))
        self.assertEqual(len(self.store.resume_state(task_id)), 20)

    def test_resume_state_keeps_order(self):
        task_id = self.store.create("问题")
        for index in range(3):
            self.store.checkpoint(task_id, "tool", {"i": index}, {"i": index})
        state = self.store.resume_state(task_id)
        self.assertEqual(len(state), 3)
        self.assertEqual([row["payload"]["i"] for row in state], [0, 1, 2])


if __name__ == "__main__":
    unittest.main()
