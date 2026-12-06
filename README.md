# AI Learning

我的 AI 学习笔记和动手实验。每章的 `笔记/` 放原理和源码解读，各实践项目的 README 说明怎样运行和验证。

| 章节 | 笔记 | 代码实践 |
| --- | --- | --- |
| 1. 基础 | [大模型基础与调用](1.%20基础/笔记/1.%20基础概念.md) | — |
| [2. RAG](2.%20RAG/README.md) | [从原文到带引用的答案](2.%20RAG/笔记/1.%20最小RAG.md) | [手写单文档流程](2.%20RAG/rag-practice/README.md) · [LangChain 全库问答](2.%20RAG/rag-langchain/README.md) |
| 3. Agent | [工具调用](3.%20Agent/笔记/1.%20Agent%20与工具调用.md) · [状态](3.%20Agent/笔记/2.%20Agent%20状态.md) · [记忆](3.%20Agent/笔记/3.%20Agent%20记忆.md) · [MCP](3.%20Agent/笔记/4.%20MCP%20接入与执行机制.md) | [工具调用、状态恢复与 MCP](3.%20Agent/agent-practice/README.md) |
| 4. 概念实践 | [A2A 与远程 Agent](4.%20概念实践/笔记/A2A.md) · [用 OpenTelemetry 追踪跨进程调用](4.%20概念实践/笔记/可观测.md) | [A2A](4.%20概念实践/a2a/README.md) · [OpenTelemetry](4.%20概念实践/otel/README.md) |
| 5. 系统实践 | — | [公司风险识别系统](5.%20系统实践/risk-agent/README.md) |

第 5 章把前四章的技术拼成一个能跑的系统：本体约束、实体对齐、规则引擎、混合检索、带证据编号的 agent、数据源适配器、动作审批。所有结论都能回溯到原文页码。

## 运行实验

第一次运行可以从第三章开始。在仓库根目录用 Python 3.10 或以上版本执行下面的脚本。首次运行会下载 MCP SDK，默认的工具调用、状态恢复和 MCP 实验均在本地运行。

```sh
"./3. Agent/agent-practice/run.command"
```

运行全库问答请从第二章的 LangChain 项目进入。它按来源清单处理 Markdown、AsciiDoc 和 PDF，使用本地 E5 做跨文档检索，并可调用 MiniMax 生成带引用的答案。 [全库问答运行说明](2.%20RAG/rag-langchain/README.md)

## 资料与授权

仓库保留语料来源清单和许可证。原始 Markdown、AsciiDoc 和 PDF 统一放在本地 `corpus/`，可按来源清单下载。虚拟环境、API 密钥和运行产物也由本地环境管理。

本仓库公开供阅读和学习。原创笔记和示例代码目前尚未指定统一的开源许可证。第三方文章、图书和所引用的项目各有自己的授权条款，资料目录保留了相应的来源与许可说明。 [语料来源与授权](2.%20RAG/Java面经知识库/README.md#来源与授权)
