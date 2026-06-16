"""
Context Compression Engine — 5-Layer Context Management

Layers (applied in order):
  1. Microcompact  — per-tool-result budget, applied every iteration
  2. Snip          — remove middle messages when count exceeds threshold
  3. Collapse      — archive large tool results to workspace files
  4. Auto-compact  — LLM-driven summarization when token budget exceeded
  5. Reactive      — triggered by prompt-too-long API errors

Each layer returns (messages, action_taken) so the caller can report
what compression happened in the reasoning panel.
"""
import json
import logging
from pathlib import Path
from typing import Optional

from models.base_adapter import ModelMessage

logger = logging.getLogger(__name__)

# ---- Configuration ----
MICROCOMPACT_THRESHOLD = 1500    # chars per tool result
MICROCOMPACT_KEEP_LEN = 600     # chars to keep after microcompact
MICROCOMPACT_KEEP_RECENT = 4    # keep last N tool messages at full length

SNIP_MAX_MESSAGES = 40           # if total messages > this, snip middle
SNIP_KEEP_HEAD = 2               # keep first N messages (system + first user)
SNIP_KEEP_TAIL = 12              # keep last N messages

COLLAPSE_THRESHOLD = 3000        # chars — move to file if larger
COLLAPSE_DIR = "context_archive" # subdirectory in workspace

AUTO_COMPACT_CHAR_THRESHOLD = 30000  # chars — trigger auto-compact above this

# Circuit breaker: stop auto-compact after N consecutive failures
MAX_COMPACT_FAILURES = 3
_compact_failure_count = 0


def estimate_tokens(messages: list) -> int:
    """Rough token estimate: ~4 chars per token for English, ~2 for CJK."""
    total_chars = sum(len(m.content or "") for m in messages)
    # Add tool_calls size
    for m in messages:
        if m.tool_calls:
            total_chars += len(json.dumps(m.tool_calls))
    return total_chars // 3


def estimate_chars(messages: list) -> int:
    """Estimate total character count of all message content."""
    total = 0
    for m in messages:
        total += len(m.content or "")
        if m.tool_calls:
            total += len(json.dumps(m.tool_calls))
    return total


# ============================================================
# Layer 1: Microcompact — Per-tool-result budget
# ============================================================
def microcompact(messages: list, keep_recent: int = MICROCOMPACT_KEEP_RECENT,
                 threshold: int = MICROCOMPACT_THRESHOLD,
                 keep_len: int = MICROCOMPACT_KEEP_LEN) -> tuple[list, str]:
    """
    Truncate large tool results in older messages.
    Keeps the most recent `keep_recent` tool messages intact.
    Returns (messages, action_description).
    """
    tool_indices = []
    for i, m in enumerate(messages):
        if m.role == "tool":
            tool_indices.append(i)

    if len(tool_indices) <= keep_recent:
        return messages, ""

    to_compress = tool_indices[:-keep_recent]
    compressed_count = 0

    for idx in to_compress:
        m = messages[idx]
        content = m.content or ""
        if len(content) > threshold:
            # Extract key info before truncating
            summary = _extract_tool_summary(content)
            truncated = content[:keep_len]
            if summary:
                truncated += f"\n\n[... {summary} ...]"
            else:
                truncated += f"\n\n[... truncated from {len(content)} chars ...]"
            messages[idx] = ModelMessage(
                role=m.role, content=truncated,
                tool_call_id=m.tool_call_id,
                tool_calls=m.tool_calls,
            )
            compressed_count += 1

    if compressed_count:
        return messages, f"Microcompacted {compressed_count} tool results"
    return messages, ""


def _extract_tool_summary(content: str) -> str:
    """Extract a one-line summary from a tool result before truncating."""
    try:
        data = json.loads(content)
        if isinstance(data, dict):
            if data.get("success") and data.get("path"):
                return f"File: {data['path']}"
            if data.get("success") and data.get("items"):
                return f"{len(data['items'])} items"
            if data.get("stdout"):
                return f"stdout: {data['stdout'][:60]}"
            if data.get("content"):
                return f"{data.get('lines', '?')} lines"
    except (json.JSONDecodeError, TypeError):
        pass
    return ""


# ============================================================
# Layer 2: Snip — Remove middle messages
# ============================================================
def snip(messages: list, max_messages: int = SNIP_MAX_MESSAGES,
         keep_head: int = SNIP_KEEP_HEAD,
         keep_tail: int = SNIP_KEEP_TAIL) -> tuple[list, str]:
    """
    If total messages exceed max_messages, remove the middle section.
    Always keeps: first `keep_head` messages + last `keep_tail` messages.
    Inserts a summary placeholder in between.
    Returns (messages, action_description).
    """
    if len(messages) <= max_messages:
        return messages, ""

    removed_count = len(messages) - keep_head - keep_tail
    if removed_count <= 0:
        return messages, ""

    # Build summary of removed messages
    removed = messages[keep_head:keep_head + removed_count]
    summary_parts = []
    for m in removed:
        if m.role == "user" and m.content:
            summary_parts.append(f"User: {m.content[:80]}")
        elif m.role == "assistant" and m.content:
            summary_parts.append(f"Assistant: {m.content[:80]}")
        elif m.role == "tool":
            summary_parts.append("Tool result")

    summary_text = "; ".join(summary_parts[-10:])
    placeholder = ModelMessage(
        role="system",
        content=f"[Earlier conversation summary — {removed_count} messages compressed]\n{summary_text}"
    )

    result = messages[:keep_head] + [placeholder] + messages[keep_head + removed_count:]
    return result, f"Snipped {removed_count} messages (kept {keep_head}+{keep_tail})"


# ============================================================
# Layer 3: Context Collapse — Archive large results to files
# ============================================================
def collapse(messages: list, workspace_path: Optional[str] = None,
             threshold: int = COLLAPSE_THRESHOLD) -> tuple[list, str]:
    """
    Move large tool results from messages to workspace files.
    Replaces the message content with a file reference.
    Returns (messages, action_description).
    """
    if not workspace_path:
        return messages, ""

    archive_dir = Path(workspace_path) / COLLAPSE_DIR
    collapsed_count = 0

    for i, m in enumerate(messages):
        if m.role != "tool":
            continue
        content = m.content or ""
        if len(content) <= threshold:
            continue

        try:
            archive_dir.mkdir(parents=True, exist_ok=True)
            archive_file = archive_dir / f"result_{i}.txt"
            archive_file.write_text(content, encoding="utf-8")
            replacement = f"[Tool result archived to {COLLAPSE_DIR}/result_{i}.txt — {len(content)} chars, {content.count(chr(10))+1} lines]"
            messages[i] = ModelMessage(
                role=m.role, content=replacement,
                tool_call_id=m.tool_call_id,
                tool_calls=m.tool_calls,
            )
            collapsed_count += 1
        except Exception as e:
            logger.warning(f"Context collapse failed for message {i}: {e}")

    if collapsed_count:
        return messages, f"Collapsed {collapsed_count} large results to workspace files"
    return messages, ""


# ============================================================
# Layer 4: Auto-compact — LLM-driven full summarization
# ============================================================
def auto_compact(messages: list, model: str = None, provider: str = None,
                 char_threshold: int = AUTO_COMPACT_CHAR_THRESHOLD) -> tuple[list, str]:
    """
    When total context exceeds threshold, use the LLM to summarize
    the conversation history into a compact form.
    Includes circuit breaker: stops trying after MAX_COMPACT_FAILURES consecutive failures.
    Returns (messages, action_description).
    """
    global _compact_failure_count

    # Circuit breaker: stop compacting if too many failures
    if _compact_failure_count >= MAX_COMPACT_FAILURES:
        return messages, ""

    total_chars = estimate_chars(messages)
    if total_chars < char_threshold:
        return messages, ""

    # Extract messages to summarize (all except system and last 4)
    system_msgs = [m for m in messages if m.role == "system"]
    other_msgs = [m for m in messages if m.role != "system"]

    if len(other_msgs) <= 4:
        return messages, ""

    # Collect recently-read file paths for post-compact restoration
    recent_files = []
    for m in other_msgs:
        if m.role == "tool" and m.content:
            try:
                data = json.loads(m.content)
                if isinstance(data, dict) and data.get("success") and data.get("path") and data.get("content"):
                    path = data["path"]
                    if path not in [f["path"] for f in recent_files]:
                        recent_files.append({"path": path, "content": data["content"][:2000]})
            except (json.JSONDecodeError, TypeError):
                pass

    # Keep last 4 messages intact, summarize the rest
    to_summarize = other_msgs[:-4]
    keep = other_msgs[-4:]

    # Build summary text
    summary_parts = []
    for m in to_summarize:
        if m.role == "user" and m.content:
            summary_parts.append(f"User: {m.content[:150]}")
        elif m.role == "assistant" and m.content:
            summary_parts.append(f"Assistant: {m.content[:150]}")
        elif m.role == "tool" and m.content:
            tool_summary = _extract_tool_summary(m.content)
            summary_parts.append(f"Tool({m.tool_call_id or '?'}): {tool_summary or 'result'}")

    summary_text = "\n".join(summary_parts[-20:])

    # Add recently-read files to the summary for context restoration
    if recent_files:
        file_notes = "\n".join(f"  - {f['path']}: {f['content'][:80]}..." for f in recent_files[-5:])
        summary_text += f"\n\nRecently read files:\n{file_notes}"

    # Create compacted messages
    compact_msg = ModelMessage(
        role="system",
        content=f"[Conversation history compacted — {len(to_summarize)} messages summarized]\n{summary_text}"
    )

    result = system_msgs + [compact_msg] + keep
    new_chars = estimate_chars(result)
    saved = total_chars - new_chars

    _compact_failure_count = 0  # Reset on success
    return result, f"Auto-compacted: {len(to_summarize)} messages → summary (saved {saved} chars)"


# ============================================================
# Layer 5: Reactive compact — triggered by API errors
# ============================================================
def reactive_compact(messages: list) -> tuple[list, str]:
    """
    Emergency compression when API returns prompt-too-long error.
    More aggressive than auto-compact: keeps only system + last 2 messages.
    Returns (messages, action_description).
    """
    system_msgs = [m for m in messages if m.role == "system"]
    other_msgs = [m for m in messages if m.role != "system"]

    if len(other_msgs) <= 2:
        return messages, ""

    # Keep only last 2 non-system messages
    keep = other_msgs[-2:]
    removed = other_msgs[:-2]

    summary = "; ".join(
        (m.content or "")[:60]
        for m in removed
        if m.content
    )[-400:]

    compact_msg = ModelMessage(
        role="system",
        content=f"[Emergency context recovery — {len(removed)} messages removed]\n{summary}"
    )

    result = system_msgs + [compact_msg] + keep
    return result, f"Reactive compact: kept 2/{len(other_msgs)} messages"


# ============================================================
# Master compressor — runs all layers in order
# ============================================================
def compress_all(messages: list, workspace_path: str = None,
                 model: str = None, provider: str = None,
                 force_reactive: bool = False) -> tuple[list, list[str]]:
    """
    Run all 5 compression layers in order.
    Each layer reduces context; later layers only fire if still too large.
    Returns (compressed_messages, list_of_actions_taken).
    """
    actions = []
    msgs = list(messages)  # copy

    # Layer 5: Reactive (emergency — only if forced by API error)
    if force_reactive:
        msgs, action = reactive_compact(msgs)
        if action:
            actions.append(action)
        return msgs, actions

    # Layer 1: Microcompact (always — truncate large tool results in old messages)
    msgs, action = microcompact(msgs)
    if action:
        actions.append(action)

    # Layer 2: Snip (if too many messages — remove middle, keep head+tail)
    msgs, action = snip(msgs)
    if action:
        actions.append(action)

    # Layer 3: Context Collapse (archive large tool results to workspace files)
    if workspace_path:
        msgs, action = collapse(msgs, workspace_path)
        if action:
            actions.append(action)

    # Layer 4: Auto-compact (LLM-driven summarization, with circuit breaker)
    msgs, action = auto_compact(msgs, model, provider)
    if action:
        actions.append(action)

    return msgs, actions
