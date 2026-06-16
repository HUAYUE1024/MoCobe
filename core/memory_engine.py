"""
MoCobe Memory Engine — Cross-Session Knowledge Consolidation

Runs periodically to:
1. Orient  — scan memory directory and session transcripts
2. Gather  — collect signals from recent conversations
3. Consolidate — merge knowledge into topic-based memory files
4. Prune   — update index, trim excess, deduplicate

Memory structure:
  data/memory/
    index.md           — master index of all topics
    topics/            — one file per topic
      python-tips.md
      project-notes.md
      ...
    daily/             — daily session logs
      2026-06-14.md
    sessions/          — per-session summaries
      {conv_id}.md
"""
import os
import json
import logging
import sqlite3
from pathlib import Path
from datetime import datetime, timezone, timedelta
from typing import Optional

from core.timezone import now_ts

logger = logging.getLogger(__name__)

MEMORY_DIR = Path(__file__).parent.parent / "data" / "memory_knowledge"
MEMORY_DIR.mkdir(parents=True, exist_ok=True)
TOPICS_DIR = MEMORY_DIR / "topics"
TOPICS_DIR.mkdir(parents=True, exist_ok=True)
DAILY_DIR = MEMORY_DIR / "daily"
DAILY_DIR.mkdir(parents=True, exist_ok=True)
SESSIONS_DIR = MEMORY_DIR / "sessions"
SESSIONS_DIR.mkdir(parents=True, exist_ok=True)

INDEX_PATH = MEMORY_DIR / "index.md"
LOCK_PATH = MEMORY_DIR / ".consolidate-lock"

# How often to consolidate (seconds)
CONSOLIDATE_INTERVAL = 3600  # 1 hour


def _now_china():
    """Current time in UTC+8."""
    return datetime.now(timezone(timedelta(hours=8)))


def _is_locked() -> bool:
    """Check if consolidation lock is held."""
    if not LOCK_PATH.exists():
        return False
    try:
        # Lock expires after 5 minutes
        mtime = LOCK_PATH.stat().st_mtime
        if now_ts() - mtime > 300:
            LOCK_PATH.unlink()
            return False
        return True
    except Exception:
        return False


def _acquire_lock() -> bool:
    """Acquire consolidation lock."""
    if _is_locked():
        return False
    try:
        LOCK_PATH.write_text(str(os.getpid()), encoding="utf-8")
        return True
    except Exception:
        return False


def _release_lock():
    """Release consolidation lock."""
    try:
        if LOCK_PATH.exists():
            LOCK_PATH.unlink()
    except Exception:
        pass


# ============================================================
# PHASE 1: ORIENT — Scan current state
# ============================================================
def orient() -> dict:
    """Scan memory directory and gather current state."""
    state = {
        "existing_topics": [],
        "existing_sessions": [],
        "daily_logs": [],
        "index_exists": INDEX_PATH.exists(),
    }

    for f in TOPICS_DIR.glob("*.md"):
        state["existing_topics"].append(f.stem)

    for f in SESSIONS_DIR.glob("*.md"):
        state["existing_sessions"].append(f.stem)

    for f in DAILY_DIR.glob("*.md"):
        state["daily_logs"].append(f.stem)

    return state


# ============================================================
# PHASE 2: GATHER — Collect signals from conversations
# ============================================================
def gather(limit: int = 10) -> list[dict]:
    """Gather recent conversation data for consolidation."""
    db_path = Path(__file__).parent.parent / "data" / "memory.db"
    if not db_path.exists():
        return []

    signals = []
    try:
        conn = sqlite3.connect(str(db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row

        # Get recent conversations with messages
        convs = conn.execute(
            "SELECT * FROM conversations ORDER BY updated_at DESC LIMIT ?",
            (limit,)
        ).fetchall()

        for conv in convs:
            messages = conn.execute(
                "SELECT role, content FROM messages WHERE conversation_id = ? ORDER BY timestamp",
                (conv["id"],)
            ).fetchall()

            if not messages:
                continue

            # Extract key information
            user_msgs = [m["content"][:200] for m in messages if m["role"] == "user" and m["content"]]
            assistant_msgs = [m["content"][:200] for m in messages if m["role"] == "assistant" and m["content"]]

            signals.append({
                "conv_id": conv["id"],
                "title": conv["title"],
                "user_id": conv["user_id"] if "user_id" in [c[0] for c in conn.execute("PRAGMA table_info(conversations)").fetchall()] else 0,
                "message_count": len(messages),
                "user_summaries": user_msgs[:5],
                "assistant_summaries": assistant_msgs[:5],
                "updated_at": conv["updated_at"],
            })

        conn.close()
    except Exception as e:
        logger.error(f"Gather failed: {e}")

    return signals


# ============================================================
# PHASE 3: CONSOLIDATE — Merge into topic files
# ============================================================
def consolidate(signals: list[dict]) -> list[str]:
    """Consolidate gathered signals into topic-based memory files."""
    actions = []

    if not signals:
        return actions

    now = _now_china()
    today = now.strftime("%Y-%m-%d")
    timestamp = now.strftime("%Y-%m-%d %H:%M")

    # 3a. Write daily log
    daily_path = DAILY_DIR / f"{today}.md"
    daily_entries = []
    for sig in signals:
        conv_id = sig["conv_id"]
        title = sig["title"] or "无标题"
        msg_count = sig["message_count"]
        user_msgs = sig["user_summaries"]
        first_user = user_msgs[0] if user_msgs else "(无消息)"
        daily_entries.append(f"- **{title}** ({conv_id}, {msg_count}条): {first_user[:80]}")

    if daily_entries:
        header = f"# 每日记录 {today}\n\n## 对话摘要\n"
        content = header + "\n".join(daily_entries) + "\n"
        _append_unique(daily_path, content, marker=today)
        actions.append(f"更新日志 {today}.md")

    # 3b. Write per-session summaries
    for sig in signals:
        conv_id = sig["conv_id"]
        session_path = SESSIONS_DIR / f"{conv_id}.md"
        if session_path.exists():
            continue  # Don't overwrite existing

        lines = [f"# 对话: {sig['title'] or conv_id}\n"]
        lines.append(f"- ID: {conv_id}")
        lines.append(f"- 消息数: {sig['message_count']}")
        lines.append(f"- 更新时间: {timestamp}\n")

        if sig["user_summaries"]:
            lines.append("## 用户请求")
            for msg in sig["user_summaries"]:
                lines.append(f"- {msg[:120]}")

        if sig["assistant_summaries"]:
            lines.append("\n## AI 回复摘要")
            for msg in sig["assistant_summaries"]:
                lines.append(f"- {msg[:120]}")

        session_path.write_text("\n".join(lines), encoding="utf-8")
        actions.append(f"记录会话 {conv_id}")

    # 3c. Extract topics and update topic files
    topic_signals = _extract_topics(signals)
    for topic, entries in topic_signals.items():
        topic_path = TOPICS_DIR / f"{topic}.md"
        lines = []
        for entry in entries:
            lines.append(f"- [{timestamp}] {entry[:120]}")
        _append_unique(topic_path, f"## {topic}\n" + "\n".join(lines) + "\n", marker=topic)
        actions.append(f"更新主题 {topic}")

    return actions


def _extract_topics(signals: list[dict]) -> dict[str, list[str]]:
    """Extract topic keywords from signals and group entries."""
    topic_map = {
        "python": ["python", "代码", "function", "编程", "class", "import"],
        "web": ["html", "css", "javascript", "react", "vue", "网页", "前端"],
        "data": ["csv", "json", "数据", "分析", "统计", "table"],
        "file-ops": ["文件", "file", "目录", "directory", "创建", "写入"],
        "debug": ["error", "bug", "错误", "修复", "调试", "debug"],
        "search": ["搜索", "search", "查找", "news", "research"],
        "creative": ["文章", "story", "写作", "creative", "翻译"],
    }

    results = {}
    for sig in signals:
        text = " ".join(sig.get("user_summaries", [])).lower()
        for topic, keywords in topic_map.items():
            if any(kw in text for kw in keywords):
                entry = f"{sig['title']}: {sig['user_summaries'][0][:80]}" if sig['user_summaries'] else sig['title']
                if topic not in results:
                    results[topic] = []
                results[topic].append(entry)

    return results


def _append_unique(path: Path, content: str, marker: str = ""):
    """Append content to file, avoiding duplicate markers."""
    existing = ""
    if path.exists():
        existing = path.read_text(encoding="utf-8")
        if marker and marker in existing:
            return  # Already has this marker
    with open(path, "a", encoding="utf-8") as f:
        f.write("\n" + content)


# ============================================================
# PHASE 4: PRUNE — Update index, trim excess
# ============================================================
def prune(state: dict) -> list[str]:
    """Update index file and trim excess data."""
    actions = []

    # Update index
    index_lines = ["# MoCobe Memory Index\n"]
    index_lines.append(f"Last updated: {_now_china().strftime('%Y-%m-%d %H:%M')}\n")

    # Topics
    topics = sorted(TOPICS_DIR.glob("*.md"))
    if topics:
        index_lines.append("## 主题知识库")
        for t in topics:
            lines = len(t.read_text(encoding="utf-8").split("\n"))
            index_lines.append(f"- [{t.stem}]({t.name}) ({lines} 行)")

    # Recent sessions
    sessions = sorted(SESSIONS_DIR.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)[:10]
    if sessions:
        index_lines.append("\n## 最近会话")
        for s in sessions:
            index_lines.append(f"- [{s.stem}]({s.name})")

    # Daily logs
    daily = sorted(DAILY_DIR.glob("*.md"), reverse=True)[:7]
    if daily:
        index_lines.append("\n## 每日记录")
        for d in daily:
            index_lines.append(f"- [{d.stem}]({d.name})")

    INDEX_PATH.write_text("\n".join(index_lines), encoding="utf-8")
    actions.append("更新索引")

    # Trim old session files (> 30 days)
    cutoff = now_ts() - 30 * 86400
    for f in SESSIONS_DIR.glob("*.md"):
        if f.stat().st_mtime < cutoff:
            f.unlink()
            actions.append(f"清理旧会话 {f.stem}")

    # Trim old daily logs (> 60 days)
    cutoff_daily = now_ts() - 60 * 86400
    for f in DAILY_DIR.glob("*.md"):
        if f.stat().st_mtime < cutoff_daily:
            f.unlink()

    return actions


# ============================================================
# PUBLIC API
# ============================================================
def should_consolidate() -> bool:
    """Check if consolidation should run."""
    if _is_locked():
        return False
    # Check last consolidation time
    if not INDEX_PATH.exists():
        return True
    mtime = INDEX_PATH.stat().st_mtime
    return (now_ts() - mtime) > CONSOLIDATE_INTERVAL


def run_consolidation() -> dict:
    """Run the full 4-phase consolidation pipeline."""
    if not _acquire_lock():
        return {"skipped": True, "reason": "locked"}

    try:
        # Phase 1: Orient
        state = orient()

        # Phase 2: Gather
        signals = gather(limit=15)

        # Phase 3: Consolidate
        consolidate_actions = consolidate(signals)

        # Phase 4: Prune
        prune_actions = prune(state)

        all_actions = consolidate_actions + prune_actions
        return {"success": True, "actions": all_actions, "signals": len(signals)}

    except Exception as e:
        logger.error(f"Consolidation failed: {e}")
        return {"success": False, "error": str(e)}
    finally:
        _release_lock()


def get_memory_context(query: str = "") -> str:
    """Get relevant memory context for injection into system prompt."""
    parts = []

    # 1. Load index
    if INDEX_PATH.exists():
        try:
            idx = INDEX_PATH.read_text(encoding="utf-8")
            if idx.strip():
                parts.append("## 知识库索引\n" + idx[:500])
        except Exception:
            pass

    # 2. Search topic files for relevance
    if query:
        query_lower = query.lower()
        for f in TOPICS_DIR.glob("*.md"):
            try:
                content = f.read_text(encoding="utf-8")
                if any(word in content.lower() for word in query_lower.split() if len(word) > 2):
                    parts.append(f"## 相关知识: {f.stem}\n" + content[:300])
                    if len(parts) >= 3:
                        break
            except Exception:
                pass

    # 3. Recent session summary
    recent = sorted(SESSIONS_DIR.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)[:2]
    for f in recent:
        try:
            content = f.read_text(encoding="utf-8")
            parts.append(f"## 最近会话: {f.stem}\n" + content[:200])
        except Exception:
            pass

    return "\n\n".join(parts) if parts else ""
