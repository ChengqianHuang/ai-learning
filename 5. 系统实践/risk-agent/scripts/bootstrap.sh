#!/usr/bin/env bash
# 一键从零到可运行：建虚拟环境、装依赖、生成图谱、建索引、跑测试。
set -euo pipefail
cd "$(dirname "$0")/.."

MIRROR="https://pypi.tuna.tsinghua.edu.cn/simple"

if [ ! -d .venv ]; then
  echo "==> 创建虚拟环境"
  python3 -m venv .venv
fi

echo "==> 安装依赖"
.venv/bin/python -m pip install -q --upgrade pip
.venv/bin/python -m pip install -q -i "$MIRROR" -r requirements.txt

echo "==> 生成图谱（两份 JSON-LD → graph.ttl）"
.venv/bin/python -m sources.jsonld

echo "==> 跑测试"
.venv/bin/python -m unittest discover -s tests -p "test_*.py"

if [ -n "$(ls -A data/cninfo/pdf 2>/dev/null || true)" ]; then
  echo "==> 切块并建向量索引"
  .venv/bin/python -m retrieval.ingest
  .venv/bin/python -m retrieval.index
  echo "==> 跑本体侦察"
  .venv/bin/python -m agents.scout >/dev/null
else
  echo "==> 跳过检索层：data/cninfo/pdf 为空"
  echo "    把年报 PDF 放进去，或从 datasets 里的 source 字段取 URL 下载，再跑："
  echo "    .venv/bin/python -m retrieval.ingest && .venv/bin/python -m retrieval.index"
fi

echo
echo "就绪。启动工作台："
echo "  .venv/bin/python -m interfaces.api"
echo "  浏览器打开 http://127.0.0.1:8100"
