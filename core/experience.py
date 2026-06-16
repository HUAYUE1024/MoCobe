"""
Experience Store - Learn from successes and failures.
Tracks tool usage patterns, stores successful strategies,
and injects relevant experience into agent context.
"""
import json
import time
import logging
from pathlib import Path
from dataclasses import dataclass, field

from core.timezone import now_ts

logger = logging.getLogger(__name__)

EXPERIENCE_DB = Path(__file__).parent.parent / "data" / "experience.json"


@dataclass
class Experience:
    """A single learned experience."""
    tool: str
    task_pattern: str  # keywords that triggered this tool
    success: bool
    result_summary: str
    error_type: str = ""
    fix_applied: str = ""
    timestamp: float = field(default_factory=now_ts)
    use_count: int = 0


class ExperienceStore:
    """Persistent store of learned experiences."""

    def __init__(self, db_path: str = None):
        self.db_path = Path(db_path or EXPERIENCE_DB)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.experiences: list[dict] = []
        self.success_patterns: dict[str, list[str]] = {}  # tool -> [working patterns]
        self.failure_patterns: dict[str, list[dict]] = {}  # tool -> [{error, fix}]
        self._load()

    def _load(self):
        """Load experiences from disk."""
        if self.db_path.exists():
            try:
                with open(self.db_path, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                self.experiences = data.get('experiences', [])
                self.success_patterns = data.get('success_patterns', {})
                self.failure_patterns = data.get('failure_patterns', {})
            except Exception as e:
                logger.warning(f"Failed to load experience DB: {e}")

    def _save(self):
        """Save experiences to disk."""
        try:
            with open(self.db_path, 'w', encoding='utf-8') as f:
                json.dump({
                    'experiences': self.experiences[-500:],  # Keep last 500
                    'success_patterns': self.success_patterns,
                    'failure_patterns': self.failure_patterns,
                }, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.warning(f"Failed to save experience DB: {e}")

    def record_success(self, tool: str, task_context: str, result_summary: str):
        """Record a successful tool usage."""
        exp = {
            'tool': tool,
            'task': task_context[:100],
            'success': True,
            'result': result_summary[:200],
            'time': now_ts(),
        }
        self.experiences.append(exp)

        # Track success patterns
        if tool not in self.success_patterns:
            self.success_patterns[tool] = []
        pattern = f"{task_context[:50]} -> {result_summary[:50]}"
        if pattern not in self.success_patterns[tool]:
            self.success_patterns[tool].append(pattern)
            # Keep only last 10 patterns per tool
            self.success_patterns[tool] = self.success_patterns[tool][-10:]

        self._save()

    def record_failure(self, tool: str, task_context: str, error: str, fix: str = ""):
        """Record a failed tool usage with optional fix."""
        exp = {
            'tool': tool,
            'task': task_context[:100],
            'success': False,
            'error': error[:200],
            'fix': fix[:200] if fix else '',
            'time': now_ts(),
        }
        self.experiences.append(exp)

        # Track failure patterns
        if tool not in self.failure_patterns:
            self.failure_patterns[tool] = []
        pattern = {'error': error[:100], 'fix': fix[:100] if fix else ''}
        if pattern not in self.failure_patterns[tool]:
            self.failure_patterns[tool].append(pattern)
            self.failure_patterns[tool] = self.failure_patterns[tool][-10:]

        self._save()

    def record_tool_chain(self, tools_used: list[str], task_context: str, success: bool):
        """Record a sequence of tools used together for chain learning."""
        if len(tools_used) < 2:
            return
        chain_key = "->".join(tools_used[:5])
        entry = {
            'chain': chain_key,
            'tools': tools_used[:5],
            'task': task_context[:100],
            'success': success,
            'time': now_ts(),
        }
        self.experiences.append(entry)

        # Track in success_patterns under a special key
        store_key = f"_chain_{chain_key}"
        if success:
            if store_key not in self.success_patterns:
                self.success_patterns[store_key] = []
            self.success_patterns[store_key].append(task_context[:80])
            self.success_patterns[store_key] = self.success_patterns[store_key][-5:]

        self._save()

    def get_chain_hints(self, task_context: str) -> list[str]:
        """Find successful tool chains that match the current task context."""
        hints = []
        if not task_context:
            return hints
        lower = task_context.lower()
        # Look through success_patterns for chain entries
        for key, patterns in self.success_patterns.items():
            if key.startswith("_chain_"):
                chain = key.replace("_chain_", "")
                # Check if any pattern keyword matches the task
                for p in patterns:
                    if any(w in lower for w in p.lower().split() if len(w) > 3):
                        hints.append(f"成功的工具链: {chain}")
                        break
        return hints[:3]

    def get_experience_hint(self, tool: str, task_context: str) -> str:
        """Get relevant experience for a tool and task context."""
        hints = []

        # Check success patterns
        if tool in self.success_patterns and self.success_patterns[tool]:
            hints.append(f"Past successes with {tool}: {self.success_patterns[tool][-1]}")

        # Check failure patterns
        if tool in self.failure_patterns and self.failure_patterns[tool]:
            last_fail = self.failure_patterns[tool][-1]
            hint = f"Past failure: {last_fail['error']}"
            if last_fail['fix']:
                hint += f" (fix: {last_fail['fix']})"
            hints.append(hint)

        return "\n".join(hints) if hints else ""

    def get_stats(self) -> dict:
        """Get learning statistics."""
        total = len(self.experiences)
        success = sum(1 for e in self.experiences if e.get('success'))
        fail = total - success
        return {
            'total': total,
            'success': success,
            'fail': fail,
            'success_rate': f"{success/total*100:.0f}%" if total > 0 else "N/A",
            'tools_learned': len(self.success_patterns),
            'errors_learned': len(self.failure_patterns),
        }


# Global instance
experience_store = ExperienceStore()
