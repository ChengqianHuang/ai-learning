"""调查轨迹。

每次工具调用记一行：第几轮、什么工具、什么参数、成不成、多久、拿到什么引用。
轨迹的用途不是日志，是回答「它为什么这么做」——尤其是放弃的那些案子。

只写文件，不进图。轨迹是过程记录，不是事实。
"""
from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path


@dataclass
class Step:
    turn: int
    tool: str
    arguments: dict
    ok: bool
    ms: int
    refs: list[str] = field(default_factory=list)
    summary: str = ""
    error: str = ""


@dataclass
class Trace:
    question: str
    started: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    steps: list[Step] = field(default_factory=list)
    turns: int = 0
    tokens: int = 0

    def record(self, step: Step):
        self.steps.append(step)

    def timed(self, turn, tool, arguments):
        """配合 with 用：拿到耗时，自己填结果。"""
        return _Timer(self, turn, tool, arguments)

    def tools_used(self):
        return list(dict.fromkeys(step.tool for step in self.steps))

    def to_dict(self):
        return {
            "question": self.question,
            "started": self.started,
            "turns": self.turns,
            "tokens": self.tokens,
            "tools": self.tools_used(),
            "failed": sum(1 for step in self.steps if not step.ok),
            "steps": [asdict(step) for step in self.steps],
        }

    def save(self, path):
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        return target


class _Timer:
    def __init__(self, trace, turn, tool, arguments):
        self.trace = trace
        self.turn = turn
        self.tool = tool
        self.arguments = arguments
        self.start = None
        self.step = None

    def __enter__(self):
        self.start = time.perf_counter()
        self.step = Step(turn=self.turn, tool=self.tool, arguments=self.arguments, ok=False, ms=0)
        return self.step

    def __exit__(self, exc_type, exc, tb):
        self.step.ms = int((time.perf_counter() - self.start) * 1000)
        if exc is not None:
            self.step.ok = False
            self.step.error = f"{exc_type.__name__}: {exc}"[:200]
        self.trace.record(self.step)
        return False
