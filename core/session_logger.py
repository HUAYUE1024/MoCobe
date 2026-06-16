"""
Session Logger — Structured logging for every agent run.

Logs each agent run to structured files:
  data/experience/
    {timestamp}_{slug}/
      meta.json          — prompt, model, tokens, cost, tool summary
      response.md        — final answer text
      tools/
        001_ws_write.txt — per-tool-call: input args + output
        002_ws_read.txt
      events.jsonl       — raw SSE events

Every agent run produces one directory. Enables:
  - Post-hoc debugging ("what did the agent do?")
  - Evolution loop ("which tool chains work best?")
  - Cost tracking
"""
import json
import os
import time
import logging
from pathlib import Path
from datetime import datetime, timezone, timedelta
from core.timezone import now_ts

logger = logging.getLogger(__name__)

EXPERIENCE_DIR = Path(__file__).parent.parent / "data" / "experience"
EXPERIENCE_DIR.mkdir(parents=True, exist_ok=True)


def _slug(text, max_words=4):
    """Short slug for directory names."""
    import re
    words = re.sub(r'[^a-z0-9\s]', '', text.lower()).split()
    return '-'.join(words[:max_words]) or 'run'


class SessionLogger:
    """Logs a single agent run to structured files on disk."""

    def __init__(self, prompt: str, model: str = "", agent_name: str = ""):
        self.prompt = prompt
        self.model = model
        self.agent_name = agent_name
        self.start_time = time.time()
        self.tool_calls = []
        self.events = []
        self.files_read = {}
        self.files_written = {}
        self.token_usage = {"input": 0, "output": 0}
        self.run_dir = None

    def start(self):
        """Create the session directory."""
        ts = datetime.now(timezone(timedelta(hours=8))).strftime("%Y%m%d_%H%M%S")
        slug = _slug(self.prompt)
        self.run_dir = EXPERIENCE_DIR / f"{ts}_{slug}"
        self.run_dir.mkdir(parents=True, exist_ok=True)
        # Create tools subdirectory
        (self.run_dir / "tools").mkdir(exist_ok=True)
        return self

    def log_event(self, event: dict):
        """Log a raw SSE event."""
        self.events.append(event)
        etype = event.get("type", "")

        # Track tool calls
        if etype == "tool_call":
            self.tool_calls.append({
                "name": event.get("name", ""),
                "args": event.get("args", {}),
                "result": None,
                "is_error": False,
                "start_time": time.time(),
            })
        elif etype == "tool_result":
            # Match to last tool call
            for tc in reversed(self.tool_calls):
                if tc["result"] is None:
                    tc["result"] = event.get("result")
                    tc["duration"] = time.time() - tc.get("start_time", time.time())
                    if isinstance(tc["result"], dict):
                        tc["is_error"] = not tc["result"].get("success", False)
                    # Track file ops
                    self._track_file_op(tc["name"], tc["args"], tc["result"])
                    break
        elif etype == "content":
            # Track token usage (rough estimate)
            self.token_usage["output"] += len(event.get("content", ""))

    def _track_file_op(self, name, args, result):
        """Track file reads/writes for the summary."""
        if not isinstance(result, dict):
            return
        path = args.get("path", "") or result.get("path", "")
        if not path:
            return
        if "read" in name and result.get("content"):
            lines = result.get("lines", result["content"].count("\n") + 1)
            if path in self.files_read:
                self.files_read[path]["reads"] += 1
                self.files_read[path]["lines"] += lines
            else:
                self.files_read[path] = {"reads": 1, "lines": lines}
        elif "write" in name and result.get("success"):
            lines = args.get("content", "").count("\n") + 1
            self.files_written[path] = {"lines_written": lines}

    def finish(self, answer: str = "", error: str = ""):
        """Write all session data to disk."""
        if not self.run_dir:
            return

        duration = time.time() - self.start_time

        # 1. meta.json — compact summary
        meta = {
            "timestamp": datetime.now(timezone(timedelta(hours=8))).isoformat(),
            "prompt": self.prompt[:500],
            "model": self.model,
            "agent": self.agent_name,
            "duration_seconds": round(duration, 1),
            "tool_count": len(self.tool_calls),
            "tool_summary": [
                f"{tc['name']}({'ERR' if tc.get('is_error') else 'OK'})"
                for tc in self.tool_calls
            ],
            "files_read": self.files_read,
            "files_written": self.files_written,
            "token_usage": self.token_usage,
            "answer_length": len(answer),
            "error": error[:200] if error else None,
        }
        (self.run_dir / "meta.json").write_text(
            json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8"
        )

        # 2. response.md — final answer
        if answer:
            (self.run_dir / "response.md").write_text(answer, encoding="utf-8")

        # 3. Per-tool-call files
        tools_dir = self.run_dir / "tools"
        for i, tc in enumerate(self.tool_calls, 1):
            parts = []
            name = tc["name"]
            args = tc.get("args", {})
            err_flag = " [ERROR]" if tc.get("is_error") else ""

            parts.append(f"{name}{err_flag}")
            parts.append("=" * 40)

            # Args
            for k, v in args.items():
                val = str(v)
                if len(val) > 200:
                    val = val[:200] + "..."
                parts.append(f"{k}: {val}")

            # Result
            result = tc.get("result")
            if result is not None:
                parts.append("")
                parts.append("--- result ---")
                if isinstance(result, dict):
                    if result.get("success"):
                        parts.append("OK")
                    if result.get("content"):
                        parts.append(result["content"][:500])
                    if result.get("stdout"):
                        parts.append(f"stdout: {result['stdout'][:500]}")
                    if result.get("error"):
                        parts.append(f"ERROR: {result['error']}")
                    for key in ("path", "size", "lines", "count"):
                        if key in result:
                            parts.append(f"{key}: {result[key]}")
                else:
                    parts.append(str(result)[:500])

            fname = f"{i:03d}_{name}.txt"
            (tools_dir / fname).write_text("\n".join(parts), encoding="utf-8")

        # 4. events.jsonl
        if self.events:
            lines = [json.dumps(e, ensure_ascii=False, default=str) for e in self.events]
            (self.run_dir / "events.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")

        logger.info(f"Session logged to {self.run_dir}")
        return str(self.run_dir)


def get_experience_summary(limit: int = 10) -> list[dict]:
    """Get recent session summaries for display."""
    entries = []
    for d in sorted(EXPERIENCE_DIR.iterdir(), reverse=True):
        if not d.is_dir():
            continue
        meta_path = d / "meta.json"
        if not meta_path.exists():
            continue
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            meta["dir"] = d.name
            entries.append(meta)
        except Exception:
            pass
        if len(entries) >= limit:
            break
    return entries
