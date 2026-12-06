# 5-Agent Editorial Team (Google ADK 2.x + Gemini 4 Neon)

> **English Overview**
>
> A 5-agent deep-research and anti-AI-slop long-form writing pipeline built on **Google ADK 2.x Graph Workflow** (`Workflow`, `JoinNode`, `FunctionNode`, `RequestInput`).
> - **Topology**: `Lead` (10-to-3 conflict funnel + HITL gate) → parallel `Scout` (primary sources) ∥ `Falsifier` (counter-cases with `RED_CARD` veto) → `JoinNode` → `Writer` (full-context draft) → `Checker` (deterministic `check_draft_tone()` + dual-axis ≥ 8/10 gate, max 2 rework rounds).
> - **Deterministic Verification**: Local rule-based tone & disclaimer-bloat checker (`writing_team/tone_check.py`) plus structured JSONL run telemetry (`runs/run-log.jsonl`) for weekly prompt calibration.
> - **Quick Start (no API key required)**: `python run.py --inspect-graph` · `python run.py --check-draft path/to/draft.md` · `python -m unittest discover -s tests -v`
>
> *(Full documentation in Chinese below.)*

一个基于 **Google ADK 2.x Graph Workflow**（`Workflow` / `JoinNode` / `FunctionNode` / `RequestInput`）搭建的 5 人深度研究与去 AI 味长文写作团队，默认模型为 `gemini-4-neon`。

## 它解决什么问题

单提示词直接写长文通常会陷入三个通病：选题平庸、只靠摘要盲写、满篇“不是…而是…”和“核心是：”等 AI 腔并用免责声明叠甲。本项目把写作拆成可控的 5 节点研究流水线：

1. **Lead（主编总控）**：执行「10 选 3 冲突漏斗」，只保留高利益赌注与反常识张力的 3 个切口，由人类拍板后派发 Research Brief。
2. **Scout（一手深挖）∥ Falsifier（反方证伪）**：并行启动。Scout 追一手原件、利益链和常识量级；Falsifier 专门找最强反例和因果边界，太水直接亮 `RED_CARD` 退回改切口。
3. **Writer（深度主笔）**：强制吃透 `JoinNode` 汇合后的完整素材包与反方清单再动笔，前 150 字立钩子，产出纯净读者正文。
4. **Checker（双轴审校）**：先调用本地确定性工具 `check_draft_tone()` 扫 6 项 AI 味与免责声明膨胀指标，再对 A 轴（读者价值/钩子/节奏）与 B 轴（事实/边界）独立打分，双轴 ≥ 8 分才放行，否则精准打回（最多 2 轮）。

## 协作图拓扑（Mermaid）

```mermaid
flowchart TD
    START([START]) --> lead_angle[Lead: 10-to-3 Funnel]
    lead_angle --> angle_gate{{HITL: AngleGate}}
    angle_gate --> scout[Scout: Primary Sources]
    angle_gate --> falsifier[Falsifier: Counter Cases]
    falsifier --> falsifier_gate{Falsifier Gate}
    falsifier_gate -->|angle_gate: RED_CARD| angle_gate
    falsifier_gate -->|join_research| join_research([JoinNode])
    scout --> join_research
    join_research --> writer[Writer: Full Context Draft]
    writer --> checker[Checker + check_draft_tone]
    checker --> checker_gate{Checker Gate max 2 rounds}
    checker_gate -->|scout / falsifier| scout
    checker_gate -->|scout / falsifier| falsifier
    checker_gate -->|writer| writer
    checker_gate -->|final_gate| final_gate{{HITL: FinalGate}}
```

## 三步安装与运行

### 1. 创建虚拟环境并安装依赖（Python 3.10+）

```bash
python -m venv .venv
# Windows PowerShell: .venv\Scripts\Activate.ps1
# macOS / Linux:      source .venv/bin/activate
pip install -r requirements.txt
```

### 2. 配置环境变量（仅从环境变量读取，勿写入代码）

```powershell
# Windows PowerShell
$env:GEMINI_API_KEY="your-gemini-api-key"
```

```bash
# macOS / Linux
export GEMINI_API_KEY="your-gemini-api-key"
```

### 3. 一条命令验证与运行

```bash
# 无需 API Key：检查 ADK 2.x 真实 Workflow 拓扑、节点与边
python run.py --inspect-graph

# 无需 API Key：对任意中文 Markdown 草稿运行本地去 AI 味与防叠甲检测
python run.py --check-draft path/to/draft.md

# 需要 GEMINI_API_KEY：运行完整 5 人团队写作并交互通过人工闸门
python run.py --topic "你的选题或新闻线索"

# 查看北极星周度统计（过稿率、首过率、双轴均分）
python run.py --weekly-stats
```

## 运行测试

```bash
python -m unittest discover -s tests -v
```

## 周度自进化闭环

每次运行结束会在 `runs/run-log.jsonl` 追加一行结构化记录（轮数、A/B 轴得分、是否通过、最短板成员）。每周统计一次 `--weekly-stats`，只针对拖后腿最严重的 1 个角色微调指令，并将硬规则沉淀到 30 行以内的 `team-memory.md`。
