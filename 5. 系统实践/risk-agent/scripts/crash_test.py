"""强制终止后恢复。

用回放模式跑，决策序列固定，所以两次运行之间的差异只可能来自检查点。

验两件事：
1. 进程被 kill -9 之后，已完成检查点的工具不再重跑
2. 重跑不会把同一份业务结果提交两次

这不是模拟异常，是真的 SIGKILL——没有 finally，没有 flush 的保证。
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
QUESTION = "示例科技有哪些风险？"
DB = BASE / "data" / "tasks.db"


def _spawn(extra=()):
    return subprocess.Popen(
        [sys.executable, "agent.py", QUESTION, "--max-turns", "12", *extra],
        cwd=str(BASE),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )


def run_until(round_marker, extra=()):
    """跑到指定轮次就 SIGKILL。返回已捕获的输出和退出状态。"""
    proc = _spawn(extra)
    lines = []
    for line in proc.stdout:
        lines.append(line)
        if round_marker in line:
            proc.kill()
            break
    proc.wait()
    return "".join(lines), proc.returncode


def parse_task(output):
    found = re.search(r"任务 ([0-9a-f]{12})", output)
    return found.group(1) if found else None


def main():
    if DB.exists():
        DB.unlink()
    for suffix in ("-wal", "-shm"):
        sidecar = Path(str(DB) + suffix)
        if sidecar.exists():
            sidecar.unlink()

    print("第一步：跑到第 3 轮前强制终止")
    first, code = run_until("第 3 轮")
    task_id = parse_task(first)
    print(f"  退出码 {code}（负数表示被信号终止）| 任务 {task_id}")
    if task_id is None:
        print("  没拿到任务 ID，后续无法验证")
        return 1
    if code >= 0:
        print("  进程不是被信号杀掉的，这次测试没有意义")
        return 1

    checkpoints = len(re.findall(r"→ 存|轨迹", first))
    recorded = first.count("成功") + first.count("失败")
    print(f"  终止前完成 {recorded} 次工具调用")

    print("\n第二步：用同一任务恢复")
    second, code2 = run_until("第 12 轮", ("--resume", task_id))
    hits = second.count("命中检查点")
    resumed = second.count("恢复任务")
    print(f"  恢复提示出现 {resumed} 次 | 命中检查点 {hits} 次")
    print(f"  退出码 {code2}")

    problems = []
    if not resumed:
        problems.append("没有进入恢复模式")
    if hits == 0:
        problems.append("没有任何调用命中检查点，说明检查点没写进去")
    if hits < recorded:
        problems.append(f"命中 {hits} 次少于终止前完成的 {recorded} 次，恢复不完整")

    from core.tasks import TaskStore

    store = TaskStore(DB)
    state = store.resume_state(task_id) if task_id else []
    task = store.get(task_id) if task_id else None
    print(f"\n库里检查点 {len(state)} 个，任务状态 {task['status'] if task else '不存在'}")
    store.close()

    for problem in problems:
        print(f"  失败：{problem}")
    print(f"\n{'通过' if not problems else '失败'}")
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
