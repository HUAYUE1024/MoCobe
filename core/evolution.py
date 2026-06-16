"""
Evolution Engine — Self-optimizing agent system inspired by Meta-Harness.

Periodically analyzes session logs to:
1. Identify which tool chains succeed/fail most often
2. Extract patterns from successful vs failed sessions
3. Generate optimized prompt hints
4. Write a hints file that gets injected into the system prompt

The evolution runs automatically every N sessions, no manual intervention needed.

Data flow:
  session_logs/ → analyze → patterns → hints.md → system prompt injection
"""
import json
import logging
from pathlib import Path
from datetime import datetime, timezone, timedelta
from core.timezone import now_ts

logger = logging.getLogger(__name__)

EXPERIENCE_DIR = Path(__file__).parent.parent / "data" / "experience"
HINTS_FILE = Path(__file__).parent.parent / "data" / "evolution_hints.md"
EVOLUTION_LOG = Path(__file__).parent.parent / "data" / "evolution_log.jsonl"
REFLECTIONS_FILE = Path(__file__).parent.parent / "data" / "reflections.jsonl"

# Run evolution after this many new sessions
EVOLUTION_THRESHOLD = 5


def _now_china():
    return datetime.now(timezone(timedelta(hours=8)))


def _load_session_metas(limit: int = 50) -> list[dict]:
    """Load meta.json from recent session directories."""
    metas = []
    if not EXPERIENCE_DIR.exists():
        return metas
    dirs = sorted(EXPERIENCE_DIR.iterdir(), reverse=True)
    for d in dirs:
        if not d.is_dir():
            continue
        meta_path = d / "meta.json"
        if meta_path.exists():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                meta["_dir"] = d.name
                metas.append(meta)
            except Exception:
                pass
        if len(metas) >= limit:
            break
    return metas


def _classify_task(prompt: str) -> str:
    """Classify task type from prompt for type-aware evaluation."""
    lower = prompt.lower()
    # Math/factual: short answers expected
    math_patterns = ['calculate', 'compute', 'what is', 'how much', 'how many',
                     'sum', 'product', 'divide', 'multiply', 'plus', 'minus',
                     'equals', 'result', 'math', '+', '-', '*', '/', '=',
                     '多少', '几', '计算', '等于', '求']
    if any(w in lower for w in math_patterns):
        return "math"
    # Code: may produce files instead of text
    code_patterns = ['code', 'function', 'class', 'implement', 'write', 'program',
                     'script', 'debug', 'fix', 'refactor', '代码', '函数', '实现',
                     'app', 'api', 'component', 'module', 'todo', 'website',
                     'react', 'vue', 'angular', 'flask', 'django', 'express',
                     'python', 'javascript', 'typescript', 'html', 'css',
                     '创建', '搭建', '开发', 'project', '项目', 'file', '文件']
    if any(w in lower for w in code_patterns):
        return "code"
    # Creative: long answers expected
    creative_patterns = ['write', 'story', 'essay', 'poem', 'creative', 'design',
                         '写', '故事', '文章', '设计', '创意']
    if any(w in lower for w in creative_patterns):
        return "creative"
    # Search/info: medium answers
    return "general"


def _is_session_successful(m: dict) -> bool:
    """Task-type-aware success evaluation (Reflexion-inspired)."""
    if m.get("error"):
        return False
    prompt = m.get("prompt", "")
    answer_len = m.get("answer_length", 0)
    task_type = _classify_task(prompt)
    tool_summary = m.get("tool_summary", [])
    has_file_output = bool(m.get("files_written"))

    # Math: short answer is fine if tools succeeded
    if task_type == "math":
        if answer_len >= 3:
            return True
        # Even if no text answer, if calculator ran OK it's a success
        if any("calculator(OK)" in str(t) for t in tool_summary):
            return True
        return False

    # Code: success if files were written OR answer has substance
    if task_type == "code":
        if has_file_output:
            return True
        return answer_len >= 30

    # Creative: expect longer output
    if task_type == "creative":
        return answer_len >= 50

    # General: moderate threshold
    return answer_len >= 15


def analyze_sessions(metas: list[dict]) -> dict:
    """Analyze session logs and extract patterns (Reflexion + CoVe inspired)."""
    if not metas:
        return {}

    total = len(metas)
    total_tools = sum(m.get("tool_count", 0) for m in metas)
    total_errors = sum(
        1 for m in metas
        for ts in [m.get("tool_summary", [])]
        if isinstance(ts, list)
        for t in ts
        if "ERR" in str(t)
    )

    # Tool frequency
    tool_freq = {}
    for m in metas:
        for ts in [m.get("tool_summary", [])]:
            if isinstance(ts, list):
                for t in ts:
                    name = t.split("(")[0] if "(" in t else t
                    tool_freq[name] = tool_freq.get(name, 0) + 1

    # Task-type-aware success/failure evaluation
    successful = [m for m in metas if _is_session_successful(m)]
    failed = [m for m in metas if not _is_session_successful(m)]

    # Failure analysis by task type (Reflexion-style pattern extraction)
    failure_by_type = {}
    for m in failed:
        task_type = _classify_task(m.get("prompt", ""))
        if task_type not in failure_by_type:
            failure_by_type[task_type] = []
        failure_by_type[task_type].append(m.get("prompt", "")[:60])

    # Common tool chains in successful sessions
    good_chains = []
    for m in successful:
        summary = m.get("tool_summary", [])
        if isinstance(summary, list) and len(summary) >= 2:
            chain = [s.split("(")[0] for s in summary]
            good_chains.append(" → ".join(chain[:5]))

    # Common failure patterns
    failure_reasons = []
    for m in failed:
        if m.get("error"):
            failure_reasons.append(m["error"][:80])
        else:
            # Reflexion-style: describe what went wrong
            task_type = _classify_task(m.get("prompt", ""))
            prompt_short = m.get("prompt", "")[:50]
            answer_len = m.get("answer_length", 0)
            failure_reasons.append(f"[{task_type}] '{prompt_short}' → answer too short ({answer_len} chars)")

    # Average duration by agent
    agent_times = {}
    for m in metas:
        agent = m.get("agent", "unknown")
        dur = m.get("duration_seconds", 0)
        if agent not in agent_times:
            agent_times[agent] = []
        agent_times[agent].append(dur)

    agent_avg = {a: round(sum(durs)/len(durs), 1) for a, durs in agent_times.items() if durs}

    # Token efficiency
    avg_answer_len = sum(m.get("answer_length", 0) for m in metas) / max(total, 1)
    avg_tools = total_tools / max(total, 1)

    return {
        "total_sessions": total,
        "total_tools": total_tools,
        "total_errors": total_errors,
        "tool_error_rate": f"{total_errors/max(total_tools,1)*100:.1f}%",
        "avg_answer_length": round(avg_answer_len),
        "avg_tools_per_session": round(avg_tools, 1),
        "tool_frequency": dict(sorted(tool_freq.items(), key=lambda x: -x[1])[:10]),
        "good_chains": good_chains[:5],
        "failure_reasons": failure_reasons[:5],
        "failure_by_type": failure_by_type,
        "agent_avg_duration": agent_avg,
        "success_rate": f"{len(successful)/max(total,1)*100:.0f}%",
    }


def generate_hints(analysis: dict) -> str:
    """Generate optimization hints from analysis."""
    if not analysis:
        return ""

    lines = [
        "# Agent Evolution Hints",
        f"# Auto-generated on {_now_china().strftime('%Y-%m-%d %H:%M')}",
        f"# Based on {analysis.get('total_sessions', 0)} sessions",
        "",
        "## Performance Summary",
        f"- Success rate: {analysis.get('success_rate', '?')}",
        f"- Avg tools/session: {analysis.get('avg_tools_per_session', '?')}",
        f"- Tool error rate: {analysis.get('tool_error_rate', '?')}",
        f"- Avg answer length: {analysis.get('avg_answer_length', '?')} chars",
        "",
    ]

    # Tool frequency insights
    freq = analysis.get("tool_frequency", {})
    if freq:
        lines.append("## Most Used Tools")
        for name, count in list(freq.items())[:5]:
            lines.append(f"- {name}: {count} times")
        lines.append("")

    # Successful chains
    chains = analysis.get("good_chains", [])
    if chains:
        lines.append("## Successful Tool Chains")
        for chain in chains:
            lines.append(f"- {chain}")
        lines.append("")

    # Failure patterns
    failures = analysis.get("failure_reasons", [])
    if failures:
        lines.append("## Common Failures to Avoid")
        for f in failures:
            lines.append(f"- {f}")
        lines.append("")

    # Agent performance
    agent_times = analysis.get("agent_avg_duration", {})
    if agent_times:
        lines.append("## Agent Speed (avg seconds)")
        for agent, avg in sorted(agent_times.items(), key=lambda x: x[1]):
            lines.append(f"- {agent}: {avg}s")
        lines.append("")

    # Failure analysis by task type (Reflexion-style)
    failure_by_type = analysis.get("failure_by_type", {})
    if failure_by_type:
        lines.append("## Failures by Task Type")
        for task_type, prompts in failure_by_type.items():
            lines.append(f"- [{task_type}] {len(prompts)} failures: {', '.join(prompts[:3])}")
        lines.append("")

    # Optimization recommendations (ADaPT-style, task-type-aware)
    lines.append("## Recommendations")
    error_rate = analysis.get("tool_error_rate", "0%")
    try:
        rate_num = float(error_rate.replace("%", ""))
    except Exception:
        rate_num = 0

    if rate_num > 20:
        lines.append("- Tool error rate is high. Use ws_list before ws_read to verify paths exist.")
        lines.append("- Before writing files, check if they already exist to avoid conflicts.")
    if analysis.get("avg_tools_per_session", 0) > 8:
        lines.append("- Many tools per session. Consider combining related operations.")
    if analysis.get("avg_answer_length", 0) > 2000:
        lines.append("- Answers are long. Be more concise unless detail is requested.")

    # Task-type-specific recommendations
    for task_type, prompts in failure_by_type.items():
        if task_type == "math":
            lines.append("- Math tasks: always use calculator tool, verify result before answering")
        elif task_type == "code":
            lines.append("- Code tasks: write to workspace files, don't just describe code in text")
        elif task_type == "creative":
            lines.append("- Creative tasks: ensure sufficient length and detail in output")

    return "\n".join(lines)


def should_evolve() -> bool:
    """Check if enough new sessions have accumulated to trigger evolution."""
    if not EXPERIENCE_DIR.exists():
        return False
    # Count sessions newer than last evolution
    last_evolve = 0
    if EVOLUTION_LOG.exists():
        try:
            lines = EVOLUTION_LOG.read_text(encoding="utf-8").strip().split("\n")
            last_entry = json.loads(lines[-1])
            last_evolve = last_entry.get("timestamp", 0)
        except Exception:
            pass

    if not HINTS_FILE.exists():
        return True

    count = 0
    for d in EXPERIENCE_DIR.iterdir():
        if d.is_dir():
            meta = d / "meta.json"
            if meta.exists():
                try:
                    m = json.loads(meta.read_text(encoding="utf-8"))
                    ts_str = m.get("timestamp", "")
                    if ts_str:
                        from datetime import datetime as dt
                        try:
                            ts = dt.fromisoformat(ts_str).timestamp()
                            if ts > last_evolve:
                                count += 1
                        except Exception:
                            count += 1
                except Exception:
                    pass

    return count >= EVOLUTION_THRESHOLD


def run_evolution() -> dict:
    """Run the evolution analysis and generate new hints."""
    metas = _load_session_metas(50)
    if len(metas) < 3:
        return {"skipped": True, "reason": "Not enough sessions"}

    analysis = analyze_sessions(metas)
    hints = generate_hints(analysis)

    if not hints:
        return {"skipped": True, "reason": "No hints generated"}

    # Write hints file
    HINTS_FILE.write_text(hints, encoding="utf-8")

    # Log evolution event
    entry = {
        "timestamp": now_ts(),
        "sessions_analyzed": len(metas),
        "success_rate": analysis.get("success_rate", ""),
        "tool_error_rate": analysis.get("tool_error_rate", ""),
        "hints_length": len(hints),
    }
    with open(EVOLUTION_LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    logger.info(f"Evolution complete: analyzed {len(metas)} sessions, wrote {len(hints)} chars of hints")
    return {"success": True, "sessions": len(metas), "hints": len(hints)}


def get_evolution_hints() -> str:
    """Read current evolution hints for injection into system prompt."""
    if not HINTS_FILE.exists():
        return ""
    try:
        return HINTS_FILE.read_text(encoding="utf-8")
    except Exception:
        return ""


# ---- Reflexion-style persistent reflection memory ----
# Based on "Reflexion: Language Agents with Verbal Reinforcement Learning" (Shinn et al., NeurIPS 2023)
# Key idea: after failures, generate structured verbal reflections and store them.
# Next time a similar task appears, inject relevant reflections into the system prompt.


def store_reflection(prompt: str, task_type: str, reflection: str, tools_used: list[str] = None):
    """Store a Reflexion-style reflection after a failed session."""
    entry = {
        "timestamp": now_ts(),
        "prompt": prompt[:200],
        "task_type": task_type,
        "reflection": reflection,
        "tools_used": tools_used or [],
    }
    try:
        with open(REFLECTIONS_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:
        pass


def get_relevant_reflections(task_type: str, limit: int = 3) -> list[str]:
    """Retrieve reflections relevant to a task type (Reflexion memory retrieval)."""
    if not REFLECTIONS_FILE.exists():
        return []
    reflections = []
    try:
        for line in REFLECTIONS_FILE.read_text(encoding="utf-8").strip().split("\n"):
            if not line.strip():
                continue
            entry = json.loads(line)
            if entry.get("task_type") == task_type:
                reflections.append(entry.get("reflection", ""))
    except Exception:
        pass
    return reflections[-limit:]


def get_reflections_for_prompt(prompt: str) -> str:
    """Get formatted reflections for injection into system prompt."""
    task_type = _classify_task(prompt)
    reflections = get_relevant_reflections(task_type)
    if not reflections:
        return ""
    lines = [
        "## 过往反思记录 (Reflexion Memory)",
        "以下是类似任务中积累的经验教训，请参考避免重复错误：",
    ]
    for i, r in enumerate(reflections, 1):
        lines.append(f"{i}. {r}")
    return "\n".join(lines)


def generate_reflection_from_session(meta: dict) -> str:
    """Generate a structured reflection from a failed session (Reflexion pattern)."""
    prompt = meta.get("prompt", "")
    task_type = _classify_task(prompt)
    error = meta.get("error", "")
    tool_summary = meta.get("tool_summary", [])
    answer_len = meta.get("answer_length", 0)

    parts = []
    if error:
        parts.append(f"错误: {error[:100]}")

    # Analyze tool chain
    failed_tools = [t for t in tool_summary if "ERR" in str(t)]
    if failed_tools:
        parts.append(f"失败的工具: {', '.join(failed_tools[:3])}")

    # Task-specific reflection
    if task_type == "math":
        parts.append("数学任务需要确保计算器工具被正确调用，结果应简洁准确")
    elif task_type == "code":
        if answer_len < 30:
            parts.append("代码任务需要输出完整代码或创建文件，不能只给文字描述")
        parts.append("确保代码写入工作区文件并验证")
    elif task_type == "creative":
        if answer_len < 50:
            parts.append(f"创意任务回答过短({answer_len}字)，需要更充实的内容")
    else:
        if answer_len < 15:
            parts.append(f"回答过短({answer_len}字)，需要更完整的回答")

    if not parts:
        return ""

    return f"[{task_type}] {prompt[:50]}: " + "; ".join(parts)
