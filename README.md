# BidWise Agent — 智能投标助手

> 输入一份招标需求，自动完成「需求规划 → 历史标书检索 → 分章节生成 → 评审纠错」全流程，
> 产出一份可用的投标初稿 + 可追溯的引用来源 + 可量化的质量评分。

**全栈 AI Agent 展示项目**：FastAPI + React + LangGraph 多智能体 + 自研 Harness + RAG + 评测 + 可观测 + 成本控制。

## 项目简介

企业投标是一个高频、重复、耗人力的流程：投标专员要反复阅读招标文件、翻阅历史标书、拼装章节、校对格式。BidWise Agent 把这个流程自动化——输入一份招标需求，系统自动拆解需求、检索历史标书、分章节生成初稿，再由评审 Agent 对照要求纠错，最终产出**投标初稿 + 可追溯的引用来源 + 可量化的质量评分**。

明确边界：

- 产出的是**初稿**而非终稿，必须人工复核后提交；
- 不做通用写作助手，聚焦「投标」这一垂直场景，才能把评测做深。

## 核心架构

```
┌────────────────────────────────────────────────────────────┐
│                    React 前端（可视化层）                    │
│        需求输入 · Agent 执行过程可视化 · 评审结果 · 指标看板   │
└────────────────────────────┬───────────────────────────────┘
                             │ SSE 流式
┌────────────────────────────▼───────────────────────────────┐
│                FastAPI 后端（服务编排层）                    │
│            api 网关 · worker 长任务 · 鉴权 · 流式推送         │
└────────────────────────────┬───────────────────────────────┘
                             │
┌────────────────────────────▼───────────────────────────────┐
│           Supervisor 多智能体编排（LangGraph）              │
│      规划 Agent → 检索 Agent → 生成 Agent → 评审 Agent       │
│               （A2A 跨进程通信 + 状态机流转）                │
└────────────────────────────┬───────────────────────────────┘
                             │
┌────────────────────────────▼───────────────────────────────┐
│              自研 Harness（治理层）                          │
│   上下文管理 · 工具封装 · 执行隔离 · 权限/HITL · 失败恢复      │
└──────────────┬───────────────────────────┬─────────────────┘
               │                           │
┌──────────────▼──────────────┐  ┌─────────▼──────────────┐
│     RAG 检索 + 评测          │  │   可观测 + 成本控制      │
│ 向量库 / 重排 / 引用溯源     │  │  Langfuse / 指标看板     │
└─────────────────────────────┘  └────────────────────────┘
```

自上而下四层：

| 层 | 职责 | 关键选型 |
|---|---|---|
| 前端 | 需求输入 + 执行过程可视化 | React + Vite |
| 后端 | 接口封装、长任务管理、流式推送 | FastAPI + SSE |
| 编排 | 多智能体协作、状态机流转 | LangGraph + A2A |
| 治理 | 上下文/工具/隔离/权限/恢复 | 自研 Harness |

## 模块依赖关系

`uv` workspace monorepo，自底向上分层，依赖单向：

```
schemas（领域模型底座，仅依赖 pydantic）
   ↑
├── harness ──→ schemas        # 治理层
├── rag ───────→ schemas       # 检索层
   ↑
agents ──→ schemas + harness + rag   # 编排层（LangGraph）
   ↑
backend ──→ agents                   # 服务层（FastAPI）

observability：独立（W5 接入 Langfuse）
scripts/finetune：独立（torch 环境，不打进生产镜像）
```

## 技术栈

| 层 | 技术 | 说明 |
|---|---|---|
| 前端 | React + Vite | 需求输入 + Agent 执行过程可视化 |
| 后端 | FastAPI + SSE | api 网关 + worker 长任务双入口 |
| 编排 | LangGraph | Supervisor + 规划/检索/生成/评审 |
| 治理 | 自研 Harness | 上下文/工具/沙箱/权限/HITL/checkpoint |
| 检索 | RAG（Chroma/Qdrant + 重排） | 引用溯源 + 量化评测 |
| 可观测 | Langfuse | 追踪 + 成本 + 指标 |

## 目录结构

```
bidwise/
├── apps/backend/          # FastAPI 服务（api + worker 双入口，可拆分部署）
├── packages/
│   ├── schemas/           # 共享 pydantic 领域模型
│   ├── harness/           # 自研治理层（context/tools/sandbox/permission/checkpoint）
│   ├── rag/               # RAG（indexing/retrieval/eval）
│   ├── agents/            # 多智能体（supervisor + planner/retriever/generator/reviewer）
│   └── observability/     # 可观测 + 成本
├── frontend/              # React 前端
├── docker/                # Dockerfile + docker-compose
├── config/                # .env 配置
├── data/                  # 数据资产（docs/ 原始文档，eval/ 评测集）
├── scripts/finetune/      # LoRA 微调（独立 torch 环境）
├── specs/                 # 每个功能一份 spec
└── tests/                 # pytest 回归测试
```

## 快速开始

```bash
# 安装依赖（uv workspace + 全部子包，一键复现）
python -m uv sync --all-packages

# 启动 api（FastAPI 网关）
python -m uv run bidwise-api

# 启动 worker（长任务执行）
python -m uv run bidwise-worker
```
