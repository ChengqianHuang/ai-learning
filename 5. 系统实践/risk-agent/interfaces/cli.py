"""命令行入口：解析参数、组装运行时、跑一次调查、打印报告与审计。"""
import argparse
import os
import sys
from functools import partial
from pathlib import Path

from agents.investigator import render, run
from agents.model_adapter import minimax_reply, replay_reply
from core.env import load_env
from core.runtime import Runtime

BASE = Path(__file__).resolve().parents[1]


def main():
    load_env()
    parser = argparse.ArgumentParser(description="本体辅助的公司风险识别 agent")
    parser.add_argument("question", nargs="?", default="示例科技有哪些风险？")
    parser.add_argument("--live", action="store_true", help="通过 MiniMax 决策")
    parser.add_argument("--data", help="图谱文件路径，默认 data/sample/sample.ttl")
    parser.add_argument(
        "--model",
        help="临时覆盖 .env 的模型，上限测试用 MiniMax-M4，日常默认 M3.1-Flash",
    )
    parser.add_argument("--max-turns", type=int, default=10)
    parser.add_argument("--resume", help="接着跑一个未完成的任务 ID，已提交的工具调用不再重跑")
    args = parser.parse_args()
    if not args.question.strip() or args.max_turns < 1:
        parser.error("问题不能为空，轮数须为正整数")
    if args.model:
        os.environ["MINIMAX_MODEL"] = args.model

    files = [Path(args.data)] if args.data else None
    runtime = Runtime(files)
    evidence = {}
    reply = minimax_reply if args.live else partial(replay_reply, evidence=evidence)
    print("真实模型模式（MiniMax）" if args.live else "离线回放模式（真实工具，预设决策序列）")
    from core.tasks import TaskStore
    from core.trace import Trace

    store = TaskStore()
    if args.resume:
        task_id = args.resume
        existing = store.resume_state(task_id)
        print(f"恢复任务 {task_id}，已有 {len(existing)} 个检查点（命中即不再调用工具）")
    else:
        task_id = store.create(args.question.strip(), args.data)
        print(f"任务 {task_id}")
    trace = Trace(question=args.question.strip())
    try:
        answer = run(
            args.question.strip(), reply, runtime, evidence, args.max_turns, trace, store, task_id
        )
        print("\n" + render(answer, evidence))
        version = store.add_report(task_id, answer)
        store.finish(task_id, answer)
        print(f"报告版本 {version}")
        actions = runtime.actions.audit_tail(3)
        if actions:
            print("\n审计尾")
            for record in actions:
                print(f"  {record['ts']} {record['actor']} {record['action']} -> {record['result']}")
    except (ValueError, RuntimeError, OSError, LookupError) as error:
        sys.stdout.flush()
        saved = trace.save(Path("data/traces") / "aborted.json")
        parser.exit(1, f"调查中止：{error}\n任务 {task_id} 未完成，可 --resume {task_id} 接着跑\n轨迹已存 {saved}\n")
    else:
        saved = trace.save(Path("data/traces") / "last.json")
        print(f"\n轨迹 {len(trace.steps)} 步，工具 {len(trace.tools_used())} 个，存 {saved}")
