"""
Memory Manager - Unified memory system with short-term and long-term memory.
Handles conversation context, summarization, and retrieval.
"""
import json
import uuid
import logging
import sqlite3
from pathlib import Path
from core.timezone import now_ts
from dataclasses import dataclass, field

from config import config
from models.base_adapter import ModelMessage

logger = logging.getLogger(__name__)


@dataclass
class Conversation:
    """A conversation session with its message history."""
    id: str
    title: str
    messages: list[ModelMessage] = field(default_factory=list)
    created_at: float = field(default_factory=now_ts)
    updated_at: float = field(default_factory=now_ts)
    summary: str = ""
    agent_name: str = ""
    model: str = ""
    metadata: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "title": self.title,
            "message_count": len(self.messages),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "summary": self.summary,
            "agent_name": self.agent_name,
            "model": self.model,
        }


class MemoryManager:
    """
    Manages conversations and context:
    - Short-term: Active conversation messages with sliding window
    - Long-term: Persistent conversation storage with search
    - Context: Token-aware message window management
    - Summarization: Auto-compress old messages
    """

    def __init__(self, db_path: str = None):
        self.db_path = db_path or config.memory.db_path
        self.conversations: dict[str, Conversation] = {}
        self._ensure_db()
        self._load_conversations()

    def _ensure_db(self):
        """Initialize SQLite database."""
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        # WAL mode for concurrent read/write safety
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA busy_timeout=5000")
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS conversations (
                id TEXT PRIMARY KEY,
                title TEXT,
                summary TEXT,
                agent_name TEXT,
                model TEXT,
                metadata TEXT,
                user_id INTEGER DEFAULT 0,
                created_at REAL,
                updated_at REAL
            )
        """)
        # Add user_id column if missing (migration)
        try:
            self.conn.execute("SELECT user_id FROM conversations LIMIT 1")
        except Exception:
            self.conn.execute("ALTER TABLE conversations ADD COLUMN user_id INTEGER DEFAULT 0")
            self.conn.commit()
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_id TEXT,
                role TEXT,
                content TEXT,
                tool_calls TEXT,
                tool_call_id TEXT,
                timestamp REAL,
                FOREIGN KEY (conversation_id) REFERENCES conversations(id)
            )
        """)
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS memories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                key TEXT,
                content TEXT,
                category TEXT,
                importance REAL DEFAULT 0.5,
                created_at REAL,
                accessed_at REAL,
                access_count INTEGER DEFAULT 0
            )
        """)
        self.conn.commit()

    def _load_conversations(self):
        """Load recent conversations from database."""
        try:
            rows = self.conn.execute(
                "SELECT * FROM conversations ORDER BY updated_at DESC LIMIT 50"
            ).fetchall()
            for row in rows:
                conv = Conversation(
                    id=row["id"],
                    title=row["title"],
                    summary=row["summary"] or "",
                    agent_name=row["agent_name"] or "",
                    model=row["model"] or "",
                    created_at=row["created_at"],
                    updated_at=row["updated_at"],
                    metadata={"user_id": row["user_id"] if "user_id" in row.keys() else 0},
                )
                self.conversations[conv.id] = conv
        except Exception as e:
            logger.error(f"Failed to load conversations: {e}")

    def create_conversation(self, title: str = None, agent_name: str = "", model: str = "", user_id: int = 0) -> Conversation:
        """Create a new conversation, optionally tied to a user."""
        conv_id = str(uuid.uuid4())[:8]
        if not title:
            title = f"Conversation {len(self.conversations) + 1}"

        conv = Conversation(
            id=conv_id,
            title=title,
            agent_name=agent_name,
            model=model,
            metadata={"user_id": user_id},
        )
        self.conversations[conv_id] = conv

        self.conn.execute(
            "INSERT INTO conversations (id, title, agent_name, model, user_id, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (conv_id, title, agent_name, model, user_id, conv.created_at, conv.updated_at),
        )
        self.conn.commit()

        return conv

    def get_conversation(self, conv_id: str) -> Conversation | None:
        """Get a conversation by ID, loading messages if needed."""
        conv = self.conversations.get(conv_id)
        if conv and not conv.messages:
            self._load_messages(conv)
        return conv

    def _load_messages(self, conv: Conversation):
        """Load messages for a conversation from database."""
        rows = self.conn.execute(
            "SELECT * FROM messages WHERE conversation_id = ? ORDER BY timestamp",
            (conv.id,),
        ).fetchall()

        conv.messages = []
        for row in rows:
            tool_calls = None
            if row["tool_calls"]:
                try:
                    tool_calls = json.loads(row["tool_calls"])
                except json.JSONDecodeError:
                    pass

            conv.messages.append(ModelMessage(
                role=row["role"],
                content=row["content"],
                tool_calls=tool_calls,
                tool_call_id=row["tool_call_id"],
            ))

    def add_message(self, conv_id: str, message: ModelMessage):
        """Add a message to a conversation."""
        conv = self.conversations.get(conv_id)
        if not conv:
            return

        conv.messages.append(message)
        conv.updated_at = now_ts()

        # Persist to database
        tool_calls_json = json.dumps(message.tool_calls) if message.tool_calls else None
        self.conn.execute(
            "INSERT INTO messages (conversation_id, role, content, tool_calls, tool_call_id, timestamp) VALUES (?, ?, ?, ?, ?, ?)",
            (conv_id, message.role, message.content, tool_calls_json, message.tool_call_id, now_ts()),
        )
        self.conn.execute(
            "UPDATE conversations SET updated_at = ? WHERE id = ?",
            (conv.updated_at, conv_id),
        )
        self.conn.commit()

        # Auto-summarize if too many messages
        if len(conv.messages) > config.memory.short_term_window * 2:
            self._auto_summarize(conv)

    def get_context_messages(self, conv_id: str, max_tokens: int = None) -> list[ModelMessage]:
        """
        Smart context compression for long conversations.
        Preserves: first message, tool results with files, recent messages.
        Compresses: verbose tool results, intermediate thinking.
        """
        conv = self.conversations.get(conv_id)
        if not conv:
            return []

        if not conv.messages:
            self._load_messages(conv)

        max_tokens = max_tokens or config.memory.max_context_tokens
        window = config.memory.short_term_window

        # If messages fit within window, return all
        if len(conv.messages) <= window:
            return conv.messages

        # Smart compression: keep important, compress the rest
        context = []

        # Always keep the first user message (original request)
        first_user = None
        for msg in conv.messages:
            if msg.role == "user":
                first_user = msg
                break
        if first_user:
            context.append(first_user)

        # Add summary if available
        if conv.summary:
            context.append(ModelMessage(
                role="system",
                content=f"[Earlier conversation summary]: {conv.summary}",
            ))

        # Keep recent messages (full detail)
        recent = conv.messages[-window:]

        # Compress older messages (between first and recent)
        old_messages = conv.messages[1:-window] if len(conv.messages) > window + 1 else []
        if old_messages:
            compressed = self._compress_messages(old_messages)
            if compressed:
                context.append(ModelMessage(
                    role="system",
                    content=f"[Previous activity]: {compressed}",
                ))

        context.extend(recent)
        return context

    def _compress_messages(self, messages: list[ModelMessage]) -> str:
        """Compress old messages into a brief summary preserving key info."""
        files_created = []
        files_read = []
        key_decisions = []
        tool_summary = []

        for msg in messages:
            if msg.role == "assistant" and msg.content:
                # Keep conclusions and decisions
                content = msg.content.strip()
                if len(content) > 20:
                    key_decisions.append(content[:100])
            if msg.role == "tool" and msg.content:
                try:
                    result = json.loads(msg.content)
                    if isinstance(result, dict):
                        if result.get("success") and result.get("path"):
                            if "write" in str(result):
                                files_created.append(result["path"])
                            elif "read" in str(result):
                                files_read.append(result["path"])
                        elif result.get("success") and result.get("stdout"):
                            tool_summary.append(f"executed code, output: {result['stdout'][:50]}")
                except (json.JSONDecodeError, TypeError):
                    pass

        parts = []
        if files_created:
            parts.append(f"Files created: {', '.join(files_created[:5])}")
        if files_read:
            parts.append(f"Files read: {', '.join(files_read[:5])}")
        if key_decisions:
            parts.append(f"Key points: {key_decisions[-1]}")
        if tool_summary:
            parts.append(f"Tools used: {len(tool_summary)} operations")

        return "; ".join(parts) if parts else ""

    def _auto_summarize(self, conv: Conversation):
        """Auto-summarize old messages when context grows too large."""
        if len(conv.messages) <= config.memory.short_term_window:
            return

        # Take messages to summarize (everything except recent window)
        window = config.memory.short_term_window
        old_messages = conv.messages[:-window]

        # Create a simple summary (could use LLM for better summaries)
        summary_parts = []
        for msg in old_messages:
            if msg.role == "user" and msg.content:
                summary_parts.append(f"User: {msg.content[:100]}")
            elif msg.role == "assistant" and msg.content:
                summary_parts.append(f"Assistant: {msg.content[:100]}")

        new_summary = " | ".join(summary_parts[-10:])  # Last 10 exchanges

        if conv.summary:
            conv.summary = conv.summary + " ... " + new_summary
        else:
            conv.summary = new_summary

        # Trim old messages from memory (keep in DB)
        conv.messages = conv.messages[-window:]

        # Update DB
        self.conn.execute(
            "UPDATE conversations SET summary = ? WHERE id = ?",
            (conv.summary, conv.id),
        )
        self.conn.commit()

    def list_conversations(self, limit: int = 50, user_id: int = 0) -> list[dict]:
        """List recent conversations filtered by user. Strict isolation."""
        if user_id:
            convs = [c for c in self.conversations.values()
                     if c.metadata.get("user_id", 0) == user_id]
        else:
            # No user — return empty (must be logged in)
            convs = []
        convs.sort(key=lambda c: c.updated_at, reverse=True)
        return [c.to_dict() for c in convs[:limit]]

    def delete_conversation(self, conv_id: str) -> bool:
        """Delete a conversation."""
        if conv_id in self.conversations:
            del self.conversations[conv_id]
            self.conn.execute("DELETE FROM messages WHERE conversation_id = ?", (conv_id,))
            self.conn.execute("DELETE FROM conversations WHERE id = ?", (conv_id,))
            self.conn.commit()
            return True
        return False

    def clear_all(self, user_id: int = 0) -> dict:
        """Delete conversations and workspace files. If user_id given, only that user's data."""
        import shutil
        from pathlib import Path

        if user_id:
            # Only clear this user's conversations
            conv_ids = [c.id for c in self.conversations.values()
                        if c.metadata.get("user_id", 0) == user_id]
            count = len(conv_ids)
            for cid in conv_ids:
                self.conn.execute("DELETE FROM messages WHERE conversation_id = ?", (cid,))
                self.conn.execute("DELETE FROM conversations WHERE id = ?", (cid,))
                if cid in self.conversations:
                    del self.conversations[cid]
            self.conn.commit()

            # Delete user's workspace directory
            ws_root = Path(self.db_path).parent / "workspaces" / f"u{user_id}"
            deleted_ws = 0
            if ws_root.exists():
                try:
                    shutil.rmtree(ws_root)
                    deleted_ws = 1
                except Exception:
                    pass
            return {"conversations_deleted": count, "workspaces_deleted": deleted_ws}
        else:
            # Clear everything (admin mode)
            count = len(self.conversations)
            self.conn.execute("DELETE FROM messages")
            self.conn.execute("DELETE FROM conversations")
            self.conn.commit()
            self.conversations.clear()

            ws_root = Path(self.db_path).parent / "workspaces"
            deleted_ws = 0
            if ws_root.exists():
                for item in ws_root.iterdir():
                    if item.is_dir() and item.name != "_default":
                        try:
                            shutil.rmtree(item)
                            deleted_ws += 1
                        except Exception:
                            pass
            return {"conversations_deleted": count, "workspaces_deleted": deleted_ws}

    def rename_conversation(self, conv_id: str, title: str) -> bool:
        """Rename a conversation."""
        conv = self.conversations.get(conv_id)
        if conv:
            conv.title = title
            self.conn.execute("UPDATE conversations SET title = ? WHERE id = ?", (title, conv_id))
            self.conn.commit()
            return True
        return False

    def search_conversations(self, query: str) -> list[dict]:
        """Search conversations by content."""
        results = []
        query_lower = query.lower()

        # Search in loaded conversations
        for conv in self.conversations.values():
            if query_lower in (conv.title or "").lower() or query_lower in (conv.summary or "").lower():
                results.append(conv.to_dict())
                continue

            # Search messages
            for msg in conv.messages:
                if msg.content and query_lower in msg.content.lower():
                    results.append(conv.to_dict())
                    break

        # Also search DB
        rows = self.conn.execute(
            "SELECT DISTINCT c.* FROM conversations c JOIN messages m ON c.id = m.conversation_id WHERE m.content LIKE ? LIMIT 20",
            (f"%{query}%",),
        ).fetchall()

        existing_ids = {r["id"] for r in results}
        for row in rows:
            if row["id"] not in existing_ids:
                results.append({
                    "id": row["id"],
                    "title": row["title"],
                    "summary": row["summary"] or "",
                    "created_at": row["created_at"],
                    "updated_at": row["updated_at"],
                })

        return results

    def save_memory(self, key: str, content: str, category: str = "general", importance: float = 0.5):
        """Save a long-term memory entry."""
        self.conn.execute(
            "INSERT INTO memories (key, content, category, importance, created_at, accessed_at) VALUES (?, ?, ?, ?, ?, ?)",
            (key, content, category, importance, now_ts(), now_ts()),
        )
        self.conn.commit()

    def recall_memories(self, query: str, category: str = None, limit: int = 5) -> list[dict]:
        """Search long-term memories."""
        if category:
            rows = self.conn.execute(
                "SELECT * FROM memories WHERE category = ? AND content LIKE ? ORDER BY importance DESC, accessed_at DESC LIMIT ?",
                (category, f"%{query}%", limit),
            ).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM memories WHERE content LIKE ? ORDER BY importance DESC, accessed_at DESC LIMIT ?",
                (f"%{query}%", limit),
            ).fetchall()

        # Update access time
        for row in rows:
            self.conn.execute(
                "UPDATE memories SET accessed_at = ?, access_count = access_count + 1 WHERE id = ?",
                (now_ts(), row["id"]),
            )
        self.conn.commit()

        return [dict(row) for row in rows]

    def branch_conversation(self, conv_id: str, message_index: int = -1, title: str = "") -> Conversation | None:
        """Branch a conversation from a specific message point.
        Creates a new conversation with messages up to message_index copied from the source.
        """
        source = self.get_conversation(conv_id)
        if not source:
            return None

        # Determine how many messages to copy
        if message_index < 0:
            # Branch from the last message
            messages_to_copy = source.messages[:message_index] if len(source.messages) > 1 else list(source.messages)
        else:
            messages_to_copy = source.messages[:message_index + 1]

        if not messages_to_copy:
            return None

        # Generate title
        if not title:
            # Find the last user message content for the title
            last_user = ""
            for m in reversed(messages_to_copy):
                if m.role == "user" and m.content:
                    last_user = m.content[:40]
                    break
            title = f"分支: {last_user}" if last_user else f"分支自 {source.title}"

        # Create new conversation — inherit user_id from source
        source_user_id = source.metadata.get("user_id", 0)
        new_conv = self.create_conversation(title=title, agent_name=source.agent_name, model=source.model, user_id=source_user_id)

        # Copy messages to new conversation
        for msg in messages_to_copy:
            self.add_message(new_conv.id, msg)

        # Add a system note
        self.add_message(new_conv.id, ModelMessage(
            role="system",
            content=f"[Branched from conversation '{source.title}' at message #{len(messages_to_copy)}]"
        ))

        return new_conv

    def close(self):
        """Close database connection."""
        self.conn.close()


# Global memory manager
memory_manager = MemoryManager()
