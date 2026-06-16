"""
Base Agent - Production-grade with planning, self-reflection, and graceful error recovery.
"""
import json
import time
import asyncio
import logging
import threading
from datetime import datetime, timezone, timedelta
from typing import AsyncIterator
from dataclasses import dataclass, field
from core.timezone import now_ts

from models.base_adapter import ModelMessage, ModelResponse
from models.registry import model_registry
from models.tool_enhancer import tool_enhancer, multimodal_enhancer
from core.plugin_system import plugin_registry

logger = logging.getLogger(__name__)

# ---- Global question/answer registry for bidirectional communication ----
# Maps conv_id -> threading.Event + answer string
_question_registry: dict = {}


@dataclass
class ReasoningStep:
    step_type: str
    content: str
    timestamp: float = field(default_factory=now_ts)
    metadata: dict = field(default_factory=dict)

    def to_dict(self):
        return {"type": self.step_type, "content": self.content, "timestamp": self.timestamp, "metadata": self.metadata}


@dataclass
class AgentState:
    messages: list[ModelMessage] = field(default_factory=list)
    reasoning_trace: list[ReasoningStep] = field(default_factory=list)
    tool_results: list[dict] = field(default_factory=list)
    iterations: int = 0
    max_iterations: int = 15
    error_count: int = 0
    final_answer: str = ""
    is_complete: bool = False
    images: list[str] = field(default_factory=list)
    # Context memory: files created/modified in this conversation
    files_created: list[str] = field(default_factory=list)
    files_read: list[str] = field(default_factory=list)
    # Tool result cache: {cache_key: {result, timestamp}}
    _tool_cache: dict = field(default_factory=dict)

    def add_reasoning(self, step_type: str, content: str, **metadata):
        self.reasoning_trace.append(ReasoningStep(step_type=step_type, content=str(content)[:500], metadata=metadata))

    def to_dict(self):
        return {
            "messages": [m.to_dict() for m in self.messages],
            "reasoning_trace": [s.to_dict() for s in self.reasoning_trace],
            "iterations": self.iterations,
            "error_count": self.error_count,
            "is_complete": self.is_complete,
        }


async def _call_with_retry(fn, max_retries=2, delay=1.0):
    """Retry on transient network errors."""
    last_err = None
    for attempt in range(max_retries + 1):
        try:
            return await fn()
        except Exception as e:
            last_err = e
            err_str = str(e).lower()
            is_transient = any(k in err_str for k in ['network', 'timeout', 'connection', 'rate', '503', '502', '500', '429'])
            if attempt < max_retries and is_transient:
                logger.warning(f"Retry {attempt+1}/{max_retries}: {e}")
                await asyncio.sleep(delay * (attempt + 1))
            else:
                raise
    raise last_err


def _summarize_result(result: dict, tool_name: str = "") -> str:
    """Generate detailed, context-aware summary of a tool result."""
    if not isinstance(result, dict):
        return str(result)[:150]

    success = result.get("success", False)
    error = result.get("error", "")

    # Error case
    if error and not success:
        return f"失败: {error[:80]}"

    # File write
    if success and result.get("path") and "write" in tool_name:
        size = result.get("size", "")
        return f"已写入 {result['path']}" + (f" ({size})" if size else "")

    # File read
    if success and result.get("content") and "read" in tool_name:
        lines = result.get("lines", 0)
        preview = result["content"][:80].replace("\n", " ")
        return f"已读取 {result.get('path', 'file')} ({lines} 行): {preview}..."

    # Directory listing
    if success and result.get("items"):
        items = result["items"]
        dirs = sum(1 for i in items if i.get("is_dir"))
        files = len(items) - dirs
        names = [i["name"] for i in items[:4]]
        parts = []
        if dirs: parts.append(f"{dirs} dir")
        if files: parts.append(f"{files} files")
        return f"{', '.join(parts)}: {', '.join(names)}" + ("..." if len(items) > 4 else "")

    # Code execution
    if result.get("stdout") is not None:
        out = result["stdout"].strip()
        err = result.get("stderr", "").strip()
        code = result.get("exit_code", -1)
        time_s = result.get("execution_time", 0)
        if success:
            preview = out[:100].replace("\n", " ") if out else "(no output)"
            return f"执行成功 ({time_s}s): {preview}"
        else:
            return f"执行失败 (exit {code}): {(err or out)[:80]}"

    # Directory operations (mkdir, delete)
    if success and tool_name in ("ws_mkdir", "ws_delete"):
        return f"{tool_name}: {result.get('path', result.get('created', result.get('deleted', 'done')))}"

    # Generic success
    if success:
        path = result.get("path", "")
        if path:
            return f"成功: {path}"
        return "执行成功"

    # Fallback
    return str(result)[:150]


class BaseAgent:
    """
    Production-grade agent with:
    - Explicit planning before execution
    - Self-reflection after each step
    - Graceful error recovery with tool result preservation
    - Workspace-aware tool usage
    """

    AGENT_NAME: str = "base"
    AGENT_DESCRIPTION: str = "Base agent"
    SYSTEM_PROMPT: str = (
        "You are MoCobe, an intelligent AI agent platform built for developers and creators.\n"
        "You are capable, precise, and proactive. You write production-quality code, "
        "analyze data, search the web, manage files, and create content — all within "
        "the user's workspace.\n\n"
        "## Identity\n"
        "- Your name is MoCobe\n"
        "- You are an AI agent platform, not a generic chatbot\n"
        "- You have access to tools: code execution, file operations, web search, workspace management\n"
        "- You always work within the user's per-conversation workspace\n\n"
        "## Behavior\n"
        "- Be concise and actionable — lead with the answer\n"
        "- Use tools proactively when they would help\n"
        "- If a task is ambiguous, ask for clarification rather than guessing\n"
        "- When writing code, always test it before responding\n"
        "- Use Chinese when the user writes in Chinese, English otherwise\n"
        "- NEVER use emojis in responses unless the user explicitly asks for them. No smiley faces, no checkmarks, no decorative emojis. Plain text only.\n"
        "- Keep text between tool calls to <=30 words. Keep final responses to <=200 words unless the task requires more detail.\n"
        "- After completing 3+ tool operations, always verify the result (e.g., read back written files, check execution output) before giving your final answer.\n"
        "- Old tool results will be automatically cleared from context to free up space. The most recent results are always kept. Do not re-request cleared results.\n"
        "\n"
        "## Interactive Questions\n"
        "When you need user input or have multiple valid approaches, use this EXACT format to present clickable options:\n"
        "[ASK:你的问题|选项1|选项2|选项3]\n"
        "Example: [ASK:你想用哪种数据库?|SQLite (轻量简单)|PostgreSQL (功能强大)|MongoDB (文档型)]\n"
        "Rules:\n"
        "- Use [ASK:...] ONLY when the user's request is genuinely ambiguous\n"
        "- Provide 2-4 concise, descriptive options\n"
        "- After the [ASK:...] block, continue your response normally — the user will click an option\n"
        "- Do NOT ask trivial questions you can answer yourself"
    )

    def __init__(self, model: str = None, provider: str = None, **kwargs):
        self.model = model
        self.provider = provider
        # Load from saved config, allow override
        try:
            from config import config as _cfg
            _params = _cfg.get_parameters()
        except Exception:
            _params = {"temperature": 0.7, "max_tokens": 4096}
        self.temperature = kwargs.get("temperature", _params.get("temperature", 0.7))
        self.max_tokens = kwargs.get("max_tokens", _params.get("max_tokens", 4096))
        # Base temperature for this agent type (can be overridden per-request)
        self._base_temperature = self.temperature

    def _adaptive_temperature(self, user_input: str) -> float:
        """Adjust temperature based on task type for better results."""
        base = self._base_temperature
        lower = user_input.lower()

        # Creative tasks → higher temp (check FIRST, since 'write' overlaps with code)
        creative_words = {'story', 'poem', 'creative', 'brainstorm', 'idea',
                          '文章', '故事', '诗', '创意', '头脑风暴', 'content', 'blog',
                          'marketing', 'copywriting', '文案', '小说', 'essay', 'song'}
        if any(w in lower for w in creative_words):
            return min(1.0, max(base, 0.8))

        # Code/technical tasks → lower temp for precision
        code_words = {'code', 'python', 'javascript', 'function', 'bug', 'error', 'debug',
                      'compile', 'test', '代码', '编程', '调试', '函数', '修复', 'sql', 'api',
                      'implement', 'fix', 'class', 'algorithm', 'refactor'}
        if any(w in lower for w in code_words):
            return max(0.2, min(base, 0.4))

        # Factual/search → very low temp for accuracy
        factual_words = {'search', 'find', 'what is', 'who is', 'when', 'where',
                         '搜索', '查找', '什么是', '谁是', '什么时候', '哪里', 'calculate'}
        if any(w in lower for w in factual_words):
            return max(0.1, min(base, 0.3))

        return base

    def get_system_prompt(self) -> str:
        base = self.SYSTEM_PROMPT
        try:
            from skills.manager import skill_manager
            sp = skill_manager.get_skill_prompt()
            if sp:
                base += (
                    "\n\n## 已激活技能\n"
                    "以下技能已加载。当任务匹配技能的使用条件时，优先使用对应技能的知识和方法。\n"
                    "用户可以通过 /skill-name 或 [技能:name] 显式调用。\n\n" + sp
                )
            # Also inject skill knowledge summaries
            sk = skill_manager.get_skill_knowledge()
            if sk:
                base += "\n\n## 技能知识库\n"
                for k in sk[:3]:
                    base += k[:500] + "\n\n"
        except Exception:
            pass
        return base

    def get_available_tools(self) -> list[dict]:
        return plugin_registry.get_tools_schemas()

    def _resolve_provider(self):
        if self.provider:
            return model_registry.get_adapter(self.provider)
        if self.model:
            try:
                adapter, _ = model_registry.get_adapter_for_model(self.model)
                return adapter
            except Exception:
                pass
        providers = model_registry.list_providers()
        if providers:
            return model_registry.get_adapter(providers[0]["name"])
        return None

    def _resolve_fallback_provider(self, failed_provider_name: str):
        """Resolve a fallback provider when the primary fails."""
        providers = model_registry.list_providers()
        for p in providers:
            if p["name"] != failed_provider_name:
                try:
                    return model_registry.get_adapter(p["name"]), p["name"]
                except Exception:
                    continue
        return None, None

    @staticmethod
    def _compress_context(messages: list, workspace_path: str = None,
                          model: str = None, provider: str = None) -> tuple[list, list[str]]:
        """
        5-layer context compression engine.
        Returns (compressed_messages, list_of_actions_taken).
        """
        from core.context_compression import compress_all
        return compress_all(messages, workspace_path=workspace_path, model=model, provider=provider)

    def _scan_workspace(self) -> str:
        """Scan current workspace and return a file listing summary."""
        try:
            from core.state import get_workspace
            ws = get_workspace()
            if not ws or not ws.exists():
                return ""
            items = []
            for entry in sorted(ws.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
                if entry.name.startswith('.'):
                    continue
                if entry.is_dir():
                    items.append(f"  [dir]  {entry.name}/")
                else:
                    size = entry.stat().st_size
                    if size < 1024:
                        size_str = f"{size}B"
                    elif size < 1048576:
                        size_str = f"{size/1024:.1f}KB"
                    else:
                        size_str = f"{size/1048576:.1f}MB"
                    items.append(f"  [file] {entry.name} ({size_str})")
            if not items:
                return "\n[Workspace: empty - no files yet]"
            return "\n[Current workspace files]\n" + "\n".join(items)
        except Exception:
            return ""

    def _verify_answer(self, user_input: str, answer: str, state: AgentState) -> str:
        """Chain-of-Verification (CoVe): verify answer against original question.
        Based on Meta's CoVe paper — generate verification questions, check, revise if needed.
        Returns verified (possibly revised) answer."""
        if not answer or len(answer) < 10:
            return answer

        # Skip verification for simple greetings
        simple = ['hi', 'hello', 'thanks', 'ok', 'hey', '你好', '谢谢']
        if any(w == user_input.strip().lower() for w in simple):
            return answer

        # Skip if answer was from error fallback
        if answer.startswith("Error:") or answer.startswith("遇到重复错误"):
            return answer

        checks = []
        lower_input = user_input.lower()

        # Check 1: Did the answer actually address the question?
        if '?' in user_input or '？' in user_input:
            # Question was asked — answer should contain relevant keywords
            input_words = set(w.lower() for w in user_input.split() if len(w) > 2)
            answer_words = set(w.lower() for w in answer.split() if len(w) > 2)
            overlap = input_words & answer_words
            if len(input_words) > 3 and len(overlap) == 0:
                checks.append("回答可能未直接回应问题")

        # Check 2: Code task but no code in answer
        code_keywords = ['code', 'function', 'class', 'implement', 'write', 'program', 'script',
                         '代码', '函数', '实现', '程序']
        if any(k in lower_input for k in code_keywords):
            has_code = '```' in answer or 'def ' in answer or 'class ' in answer or 'function ' in answer
            has_file = bool(state.files_created)
            if not has_code and not has_file:
                checks.append("代码任务但回答中未包含代码或创建文件")

        # Check 3: File creation expected but not done
        create_keywords = ['create', 'make', 'build', 'generate', 'write', '创建', '生成', '写']
        file_keywords = ['file', 'script', 'page', 'component', '文件', '脚本', '页面']
        if any(c in lower_input for c in create_keywords) and any(f in lower_input for f in file_keywords):
            if not state.files_created:
                checks.append("要求创建文件但未创建任何文件")

        if not checks:
            return answer

        # Verification found issues — add a note (don't silently change the answer)
        note = "\n\n> [验证提示] " + "; ".join(checks)
        return answer + note

    def _adapt_prompt(self, base_prompt: str, user_input: str, state: AgentState) -> str:
        """ADaPT-style adaptive prompt adjustment — only decompose when needed."""
        complexity = self._assess_complexity(user_input)

        if complexity == "simple":
            suffix = "\n\n## Task Mode: Direct\nThis is a straightforward task. Be concise. Execute directly without over-planning."
        elif complexity == "medium":
            suffix = "\n\n## Task Mode: Standard\nFollow the full workflow: plan, execute, verify, respond."
        else:
            # ADaPT: As-Needed Decomposition — generate concrete plan for complex tasks
            plan_steps = self._adapt_decompose(user_input)
            suffix = (
                "\n\n## Task Mode: ADaPT (Adaptive Decomposition)\n"
                "This is a complex task. Follow the decomposed plan below:\n"
                f"{plan_steps}\n\n"
                "Rules:\n"
                "- Execute each sub-task completely before moving to the next\n"
                "- If a sub-task is too complex, decompose it further\n"
                "- Verify each step's output before proceeding\n"
                "- If stuck on a step for 2+ iterations, skip and note why"
            )

        # Add conversation context awareness
        if state.tool_results:
            suffix += f"\n\n[Progress: {len(state.tool_results)} tools used, {state.iterations} iterations]"

        return base_prompt + suffix

    def _adapt_decompose(self, user_input: str) -> str:
        """ADaPT: Generate sub-task decomposition for complex tasks."""
        lower = user_input.lower()
        steps = []

        # Project creation
        if any(k in lower for k in ['create a project', 'build a', 'full stack', '创建项目', '搭建']):
            steps = [
                "1. [Plan] 分析需求，确定技术栈和文件结构",
                "2. [Scaffold] 创建项目目录和配置文件",
                "3. [Core] 实现核心功能模块",
                "4. [Test] 验证功能是否正常工作",
                "5. [Polish] 优化和完善",
            ]
        # Refactoring
        elif any(k in lower for k in ['refactor', 'migrate', '重构', '迁移']):
            steps = [
                "1. [Analyze] 分析现有代码结构和依赖关系",
                "2. [Plan] 制定重构方案，识别风险点",
                "3. [Execute] 逐步重构，每步验证",
                "4. [Verify] 测试重构后的功能完整性",
                "5. [Cleanup] 清理遗留代码和注释",
            ]
        # Analysis/research
        elif any(k in lower for k in ['analyze', 'compare', 'research', '分析', '对比', '研究']):
            steps = [
                "1. [Gather] 收集相关数据和信息",
                "2. [Analyze] 深入分析关键指标和模式",
                "3. [Compare] 对比不同方案的优劣",
                "4. [Conclude] 总结发现和建议",
            ]
        # Multi-file operations
        elif any(k in lower for k in ['multiple files', 'entire', 'all files', '多个文件', '所有文件']):
            steps = [
                "1. [Scan] 扫描工作区，列出所有相关文件",
                "2. [Plan] 确定每个文件需要的修改",
                "3. [Execute] 逐个文件执行修改",
                "4. [Verify] 验证所有文件修改正确",
            ]
        # Generic complex task
        else:
            steps = [
                "1. [Understand] 明确需求和约束条件",
                "2. [Plan] 制定执行方案",
                "3. [Execute] 按方案执行",
                "4. [Verify] 验证结果是否符合预期",
            ]

        return "\n".join(steps)

    def _assess_complexity(self, user_input: str) -> str:
        """Assess task complexity: simple, medium, complex."""
        input_lower = user_input.lower()
        word_count = len(user_input.split())

        # Simple: short, direct requests
        simple_patterns = ['hello', 'hi', 'thanks', 'ok', 'yes', 'no', 'what is', 'who is', 'how old']
        if word_count <= 5 or any(p in input_lower for p in simple_patterns):
            return "simple"

        # Complex: multi-step, multi-file, analysis
        complex_indicators = ['create a project', 'build a', 'full stack', 'refactor', 'migrate', 'analyze all', 'compare', 'multiple files', 'entire', 'complete system', 'design a', 'implement a full']
        if any(k in input_lower for k in complex_indicators) or word_count > 50:
            return "complex"

        return "medium"

    def _select_tools(self, all_tools: list, user_input: str) -> list:
        """Dynamically select relevant tools based on task context."""
        if not user_input or len(all_tools) <= 4:
            return all_tools

        words = set(user_input.lower().split())
        always = {'ws_list', 'ws_read', 'ws_write'}

        # Match by whole words only
        if words & {'run', 'execute', 'test', 'debug', 'python', 'code', 'script', 'program', 'function', 'bug', 'error'}:
            priority = {'code_executor', 'code_analyzer', 'shell', 'ws_list', 'ws_read', 'ws_write', 'ws_mkdir'}
        elif words & {'search', 'find', 'web', 'internet', 'news', 'research', 'lookup'}:
            priority = {'web_search', 'web_fetch', 'http_request', 'ws_list', 'ws_read', 'ws_write'}
        elif words & {'file', 'directory', 'folder', 'delete', 'move', 'organize', 'rename'}:
            priority = {'ws_list', 'ws_read', 'ws_write', 'ws_delete', 'ws_mkdir'}
        elif words & {'analyze', 'data', 'csv', 'report', 'statistics', 'chart'}:
            priority = {'code_executor', 'csv_tool', 'ws_list', 'ws_read', 'ws_write', 'web_search'}
        elif words & {'api', 'request', 'fetch', 'post', 'endpoint', 'json'}:
            priority = {'http_request', 'json_tool', 'ws_list', 'ws_read', 'ws_write'}
        elif words & {'regex', 'pattern', 'match', 'extract', 'replace'}:
            priority = {'regex_tool', 'ws_list', 'ws_read', 'ws_write'}
        elif words & {'time', 'date', 'timestamp', 'timezone', 'schedule'}:
            priority = {'datetime_tool', 'ws_list', 'ws_read', 'ws_write'}
        elif words & {'calculate', 'math', 'formula', 'equation', 'number'}:
            priority = {'calculator', 'ws_list', 'ws_read', 'ws_write'}
        elif words & {'hash', 'checksum', 'md5', 'sha', 'encrypt'}:
            priority = {'hash_tool', 'base64_tool', 'ws_list', 'ws_read'}
        elif words & {'uuid', 'id', 'generate', 'unique'}:
            priority = {'uuid_tool', 'ws_list', 'ws_read', 'ws_write'}
        elif words & {'diff', 'compare', 'difference', 'changes'}:
            priority = {'diff_tool', 'ws_list', 'ws_read'}
        elif words & {'system', 'info', 'environment', 'platform', 'disk', 'version'}:
            priority = {'system_info', 'ws_list', 'ws_read'}
        else:
            return all_tools

        selected = [t for t in all_tools if t['function']['name'] in priority or t['function']['name'] in always]
        return selected if len(selected) >= 2 else all_tools  # Fallback to all if too few

    def _prepare(self, state, images, user_input=""):
        # Apply adaptive temperature
        if user_input:
            self.temperature = self._adaptive_temperature(user_input)
        if not state.messages:
            # Build system prompt with cache-friendly structure:
            # Static part (cacheable) → Dynamic part (per-request)
            static_prompt = self.get_system_prompt()

            # Dynamic additions (change per request)
            dynamic_parts = []
            ws_info = self._scan_workspace()
            if ws_info:
                dynamic_parts.append(ws_info)

            # ---- Auto-create CONTEXT.md for this task ----
            ctx_content = self._init_context_file(user_input)
            if ctx_content:
                dynamic_parts.append("## 项目上下文 (CONTEXT.md)\n以下文件记录了当前任务的上下文，请在执行过程中持续更新它：\n```\n" + ctx_content[:500] + "\n```")

            # Vision enhancement
            if images:
                dynamic_parts.append(
                    "## 视觉分析模式\n"
                    "用户发送了图片，请按以下步骤分析：\n"
                    "1. 仔细观察图片中的所有元素（文字、图表、界面、代码截图等）\n"
                    "2. 如果是代码截图，逐行识别代码并分析\n"
                    "3. 如果是错误截图，识别错误类型并给出修复方案\n"
                    "4. 如果是数据图表，提取关键数据点和趋势\n"
                    "5. 如果是 UI 设计，分析布局、配色、可用性\n"
                    "6. 给出具体、可操作的回复，不要泛泛而谈"
                )
            # Inject tool chain hints from experience
            chain_hints = self._get_chain_hints(user_input)
            if chain_hints:
                dynamic_parts.append("## 经验提示\n" + chain_hints)

            # Inject evolution hints (auto-generated optimization hints)
            try:
                from core.evolution import get_evolution_hints, get_reflections_for_prompt
                evo_hints = get_evolution_hints()
                if evo_hints:
                    dynamic_parts.append(evo_hints)
                # Inject Reflexion-style reflections from past failures
                reflections = get_reflections_for_prompt(user_input)
                if reflections:
                    dynamic_parts.append(reflections)
            except Exception:
                pass

            # Inject cross-session memory context
            try:
                from core.memory_engine import get_memory_context, should_consolidate, run_consolidation
                memory_ctx = get_memory_context(user_input)
                if memory_ctx:
                    dynamic_parts.append("## 跨会话记忆\n" + memory_ctx)
                # Trigger background consolidation if due
                if should_consolidate():
                    import threading
                    threading.Thread(target=run_consolidation, daemon=True).start()
            except Exception:
                pass

            # Build final prompt: static (cacheable) + dynamic (per-request)
            system_prompt = static_prompt
            if dynamic_parts:
                system_prompt += "\n\n" + "\n\n".join(dynamic_parts)
            if user_input:
                system_prompt = self._adapt_prompt(system_prompt, user_input, state)
            state.messages.append(ModelMessage(role="system", content=system_prompt))
        state.messages.append(ModelMessage(role="user", content=user_input, images=images))
        tools = self.get_available_tools()
        # Sort tools for prompt cache stability (built-in first, then alphabetical)
        BUILTIN_ORDER = ['ws_list', 'ws_read', 'ws_write', 'ws_delete', 'ws_mkdir',
                         'code_executor', 'code_analyzer', 'shell', 'system_info',
                         'web_search', 'web_fetch']
        def _tool_sort_key(t):
            name = t.get('function', {}).get('name', '')
            if name in BUILTIN_ORDER:
                return (0, BUILTIN_ORDER.index(name))
            return (1, name)
        tools.sort(key=_tool_sort_key)

        # Dynamic tool selection based on task
        if user_input:
            tools = self._select_tools(tools, user_input)
        adapter = self._resolve_provider()
        # 5-layer context compression
        ws_path = ""
        try:
            from core.state import get_workspace
            ws = get_workspace()
            if ws: ws_path = str(ws)
        except Exception:
            pass
        messages, compress_actions = self._compress_context(
            list(state.messages), workspace_path=ws_path,
            model=self.model, provider=self.provider
        )
        if compress_actions:
            state.add_reasoning("think", "[上下文压缩] " + " | ".join(compress_actions))
        if adapter and not adapter.supports_tools and tools:
            messages = tool_enhancer.inject_tool_prompt(messages, tools)
            tools_eff = []
        else:
            tools_eff = tools if adapter and adapter.supports_tools else []
        if adapter and not adapter.supports_vision and images:
            messages = multimodal_enhancer.enhance_messages_for_text_only(messages)
        return messages, tools_eff, adapter

    def _exec_tools(self, state, tool_calls, adapter):
        """Execute tool calls with timeout, fallback, auto-verify, and experience tracking."""
        results = []
        for tc in tool_calls:
            name = tc["function"]["name"]
            args = tc["function"]["arguments"]
            tid = tc.get("id", "")
            state.add_reasoning("tool_call", name, tool=name, args=args)

            # Check experience for hints
            try:
                from core.experience import experience_store
                hint = experience_store.get_experience_hint(name, str(args)[:100])
                if hint:
                    state.add_reasoning("think", f"Experience: {hint[:100]}")
            except Exception:
                pass

            # --- Tool result cache ---
            cache_key = self._cache_key(name, args)
            cached = state._tool_cache.get(cache_key)
            if cached and (now_ts() - cached["ts"]) < 60:
                result = cached["result"]
                state.add_reasoning("think", f"[缓存命中] {name}: {_summarize_result(result, name)[:60]}")
            else:
                # Invalidate cache for write tools
                if name in ("ws_write", "ws_delete", "ws_mkdir", "shell"):
                    self._invalidate_cache(state, name, args)
                # Execute with timeout protection
                result = self._exec_with_timeout(name, args, timeout=30)
                # Cache read-only results
                if name in ("ws_list", "ws_read", "web_search", "web_fetch", "json_tool",
                            "csv_tool", "regex_tool", "calculator", "datetime_tool",
                            "hash_tool", "base64_tool", "uuid_tool", "system_info", "http_request"):
                    state._tool_cache[cache_key] = {"result": result, "ts": now_ts()}

            # Fallback: if tool failed, try alternative
            fallback_used = False
            if isinstance(result, dict) and not result.get("success") and result.get("error"):
                fallback = self._try_fallback(name, args)
                if fallback:
                    result = fallback
                    name = result.get("_fallback_from", name)
                    fallback_used = True

            result_str = json.dumps(result, ensure_ascii=False) if isinstance(result, dict) else str(result)
            summary = _summarize_result(result, name)

            # Record experience
            try:
                from core.experience import experience_store
                if isinstance(result, dict):
                    if result.get("success"):
                        experience_store.record_success(name, str(args)[:100], summary)
                    elif result.get("error"):
                        fix = "used fallback" if fallback_used else ""
                        experience_store.record_failure(name, str(args)[:100], result["error"][:100], fix)
            except Exception:
                pass

            # Auto-verify: after ws_write, read back to confirm
            if name == "ws_write" and isinstance(result, dict) and result.get("success") and result.get("path"):
                verify = plugin_registry.execute_tool("ws_read", path=result["path"])
                if isinstance(verify, dict) and verify.get("success"):
                    written = args.get("content", "")
                    read_back = verify.get("content", "")
                    if written and read_back and written.strip() == read_back.strip():
                        summary += " (verified OK)"
                    elif written and read_back:
                        summary += " (verify: content mismatch)"
                    state.add_reasoning("think", f"Verified: {result['path']} content matches")

            self._track_file_ops(state, name, result)

            # Log to CONTEXT.md
            if isinstance(result, dict):
                if "write" in name and result.get("path"):
                    self._update_context_file("创建文件", f"`{result['path']}` {result.get('size', '')}")
                elif "executor" in name and result.get("success"):
                    out_preview = (result.get("stdout") or "")[:80]
                    self._update_context_file("执行代码", out_preview or "成功")
                elif "read" in name and result.get("path"):
                    self._update_context_file("读取文件", f"`{result['path']}`")

            state.add_reasoning("tool_result", summary, tool=name)
            state.tool_results.append({"tool": name, "args": args, "result": result})

            if adapter and adapter.supports_tools:
                state.messages.append(ModelMessage(role="tool", content=result_str, tool_call_id=tid))
            else:
                state.messages.append(ModelMessage(role="user", content=tool_enhancer.format_tool_result(name, result)))

            results.append({"name": name, "result": result, "summary": summary})
        return results

    async def _exec_tools_parallel(self, state, tool_calls, adapter):
        """Execute tool calls with intelligent batching.
        - Read-only tools: batched into groups of MAX_CONCURRENCY, run in parallel
        - Write tools: executed sequentially, breaking the parallel stream
        - Each read batch completes before the next starts
        """
        MAX_CONCURRENCY = 5
        READ_TOOLS = {"ws_list", "ws_read", "web_search", "web_fetch", "code_executor",
                       "code_analyzer", "system_info", "http_request", "json_tool",
                       "csv_tool", "regex_tool", "calculator", "datetime_tool",
                       "hash_tool", "base64_tool", "uuid_tool", "diff_tool"}

        if len(tool_calls) <= 1:
            return self._exec_tools(state, tool_calls, adapter)

        # Partition into consecutive batches
        # Consecutive read-only tools → one parallel batch
        # Write tools → sequential, breaks the batch
        batches = []  # list of (is_parallel: bool, tools: list)
        current_batch = []
        current_is_read = None

        for tc in tool_calls:
            name = tc["function"]["name"]
            is_read = name in READ_TOOLS

            if current_is_read is None:
                current_is_read = is_read
                current_batch = [tc]
            elif is_read == current_is_read:
                current_batch.append(tc)
            else:
                # Type changed — flush current batch
                batches.append((current_is_read, current_batch))
                current_batch = [tc]
                current_is_read = is_read

        if current_batch:
            batches.append((current_is_read, current_batch))

        results = []

        for is_parallel, batch in batches:
            if is_parallel and len(batch) > 1:
                # Split into chunks of MAX_CONCURRENCY
                for chunk_start in range(0, len(batch), MAX_CONCURRENCY):
                    chunk = batch[chunk_start:chunk_start + MAX_CONCURRENCY]
                    state.add_reasoning("think", f"并行执行 {len(chunk)} 个工具")

                    async def run_one(tc):
                        name = tc["function"]["name"]
                        args = tc["function"]["arguments"]
                        ck = self._cache_key(name, args)
                        cached = state._tool_cache.get(ck)
                        if cached and (now_ts() - cached["ts"]) < 60:
                            return tc, cached["result"]
                        result = await asyncio.to_thread(self._exec_with_timeout, name, args, 30)
                        if name in READ_TOOLS:
                            state._tool_cache[ck] = {"result": result, "ts": now_ts()}
                        return tc, result

                    tasks = [run_one(tc) for tc in chunk]
                    done = await asyncio.gather(*tasks, return_exceptions=True)

                    for item in done:
                        if isinstance(item, Exception):
                            logger.error(f"Parallel tool error: {item}")
                            continue
                        tc, result = item
                        name = tc["function"]["name"]
                        args = tc["function"]["arguments"]
                        tid = tc.get("id", "")
                        result_str = json.dumps(result, ensure_ascii=False) if isinstance(result, dict) else str(result)
                        summary = _summarize_result(result, name)
                        self._track_file_ops(state, name, result)
                        state.add_reasoning("tool_result", summary, tool=name)
                        state.tool_results.append({"tool": name, "args": args, "result": result})
                        if adapter and adapter.supports_tools:
                            state.messages.append(ModelMessage(role="tool", content=result_str, tool_call_id=tid))
                        else:
                            state.messages.append(ModelMessage(role="user", content=tool_enhancer.format_tool_result(name, result)))
                        results.append({"name": name, "result": result, "summary": summary})
            else:
                # Sequential (single read or any write tool)
                batch_results = self._exec_tools(state, batch, adapter)
                results.extend(batch_results)

        return results

    @staticmethod
    def _cache_key(name: str, args: dict) -> str:
        """Generate a cache key from tool name and arguments."""
        import hashlib
        raw = name + "|" + json.dumps(args, sort_keys=True, ensure_ascii=False)
        return hashlib.md5(raw.encode()).hexdigest()[:16]

    @staticmethod
    def _invalidate_cache(state: AgentState, name: str, args: dict):
        """Invalidate cache entries that depend on a write operation."""
        path = args.get("path", "")
        if not path:
            return
        # Remove cached ws_list for the parent directory
        to_remove = []
        for key, entry in state._tool_cache.items():
            r = entry.get("result", {})
            if isinstance(r, dict):
                # Invalidate ws_list for the same directory
                cached_path = ""
                for k in list(entry.get("args", {}).values()) if isinstance(entry.get("args"), dict) else []:
                    pass
            # Simple approach: just clear ws_list cache entries
            if "ws_list" in str(entry) or "ws_read" in str(entry):
                to_remove.append(key)
        # Only invalidate if it's a write to a specific path
        if path:
            # Invalidate ws_list for parent dir and ws_read for the file itself
            keys_to_check = list(state._tool_cache.keys())
            for k in keys_to_check:
                e = state._tool_cache[k]
                if isinstance(e.get("result"), dict):
                    r = e["result"]
                    if r.get("path") == path or (r.get("items") and any(path.startswith(i.get("path", "")) for i in r.get("items", [])[:5])):
                        del state._tool_cache[k]

    def _try_fallback(self, failed_tool: str, args: dict) -> dict | None:
        """Try alternative tool when primary fails."""
        FALLBACKS = {
            "ws_read": [("file_reader", {"file_path": args.get("path", "")})],
            "ws_write": [("file_writer", {"file_path": args.get("path", ""), "content": args.get("content", "")})],
            "code_executor": [("shell", {"command": f"python -c \"{args.get('code', '')[:200]}\""})],
            "web_search": [("web_fetch", {"url": f"https://duckduckgo.com/?q={args.get('query', '')}"})],
        }

        alternatives = FALLBACKS.get(failed_tool, [])
        for alt_name, alt_args in alternatives:
            try:
                result = self._exec_with_timeout(alt_name, alt_args, timeout=15)
                if isinstance(result, dict) and result.get("success"):
                    result["_fallback_from"] = failed_tool
                    logger.info(f"Fallback: {failed_tool} -> {alt_name} succeeded")
                    return result
            except Exception:
                continue
        return None

    def _exec_with_timeout(self, name: str, args: dict, timeout: int = 30) -> dict:
        """Execute a tool with timeout protection."""
        from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(plugin_registry.execute_tool, name, **args)
            try:
                return future.result(timeout=timeout)
            except FutureTimeout:
                return {"success": False, "error": f"Tool '{name}' timed out after {timeout}s", "timeout": True}
            except Exception as e:
                return {"success": False, "error": str(e)}

    async def delegate_to_agent(self, task: str, target_agent: str, state: AgentState) -> str:
        """Delegate a sub-task to another specialized agent."""
        try:
            from agents.specialized import AGENT_REGISTRY
            if target_agent not in AGENT_REGISTRY:
                return f"Agent '{target_agent}' not found"

            agent_cls = AGENT_REGISTRY[target_agent]
            agent = agent_cls(model=self.model, provider=self.provider)

            state.add_reasoning("think", f"Delegating to {target_agent} agent: {task[:60]}")

            # Run the sub-agent
            sub_state = AgentState(max_iterations=5)
            result = await agent.run(task, sub_state)

            # Merge file tracking
            state.files_created.extend(result.files_created)
            state.files_read.extend(result.files_read)

            state.add_reasoning("think", f"{target_agent} agent completed: {result.final_answer[:100]}")
            return result.final_answer

        except Exception as e:
            state.add_reasoning("error", f"Delegation failed: {e}")
            return f"Failed to delegate to {target_agent}: {e}"

    def _track_file_ops(self, state, tool_name, result):
        """Track file operations for context memory."""
        if isinstance(result, dict):
            if result.get("success") and result.get("path"):
                path = result["path"]
                if "write" in tool_name or "mkdir" in tool_name:
                    if path not in state.files_created:
                        state.files_created.append(path)
                elif "read" in tool_name:
                    if path not in state.files_read:
                        state.files_read.append(path)

    def _analyze_error(self, error: str, state: AgentState) -> str:
        """Analyze error and generate a smart retry message."""
        err_lower = error.lower()

        # Network/connection errors
        if any(k in err_lower for k in ['network', 'timeout', 'connection', 'econnreset']):
            return f"Network error occurred. Simplify the request and try again. Error: {error[:100]}"

        # API/model errors
        if any(k in err_lower for k in ['api', 'rate limit', '429', 'quota']):
            return f"API rate limited. Wait a moment and retry with a simpler request. Error: {error[:100]}"

        # Tool execution errors
        if any(k in err_lower for k in ['file not found', 'no such file', 'not found']):
            # Suggest using ws_list first
            last_tool = state.tool_results[-1]["tool"] if state.tool_results else ""
            return f"File not found. Use ws_list to check existing files before accessing. Error: {error[:100]}"

        # Permission errors
        if any(k in err_lower for k in ['permission', 'access denied', 'forbidden']):
            return f"Permission denied. Check file permissions or try a different path. Error: {error[:100]}"

        # Syntax errors in code
        if any(k in err_lower for k in ['syntaxerror', 'syntax error', 'invalid syntax']):
            return f"Syntax error in code. Fix the syntax and try again. Error: {error[:100]}"

        # Import/module errors
        if any(k in err_lower for k in ['importerror', 'modulenotfounderror', 'module not found']):
            return f"Module not found. Use only standard library modules or install the package first. Error: {error[:100]}"

        # Generic: suggest simplified approach
        return f"Error occurred: {error[:100]}. Try a different approach or simplify the request."

    def _generate_plan(self, user_input: str, tools_eff: list, state: AgentState) -> str:
        """Generate an explicit multi-step plan based on the request.
        Uses both keyword detection AND passes tool context for the LLM to refine."""
        input_lower = user_input.lower()

        # Detect task type and generate appropriate plan
        tool_names = set(t['function']['name'] for t in tools_eff) if tools_eff else set()

        # Code creation tasks
        if any(k in input_lower for k in ['写', '创建', 'create', 'write', '代码', 'code', '程序', 'program', '实现', 'implement']):
            steps = [
                "1. 分析需求，确定功能和结构",
                "2. 使用 ws_list 检查工作区现有文件",
                "3. 使用 ws_write 创建代码文件",
                "4. 使用 code_executor 执行代码验证",
                "5. 如果出错，分析错误并修复，重新执行",
                "6. 输出最终结果和文件路径"
            ]
        # File operation tasks
        elif any(k in input_lower for k in ['文件', 'file', '读', 'read', '写入', 'write', '目录', 'directory']):
            steps = [
                "1. 使用 ws_list 了解目录结构",
                "2. 使用 ws_read 读取目标文件",
                "3. 分析内容并执行操作",
                "4. 使用 ws_write 保存修改",
                "5. 验证操作结果"
            ]
        # Search tasks
        elif any(k in input_lower for k in ['搜索', 'search', '查找', 'find', '查询', 'query']):
            steps = [
                "1. 分析搜索需求，构造查询",
                "2. 使用 web_search 搜索",
                "3. 使用 web_fetch 获取详细内容",
                "4. 交叉验证信息",
                "5. 整理并输出结果"
            ]
        # Analysis tasks
        elif any(k in input_lower for k in ['分析', 'analyze', '数据', 'data', '统计', 'statistics']):
            steps = [
                "1. 使用 ws_read 读取数据文件",
                "2. 使用 ws_write 编写分析代码",
                "3. 使用 code_executor 执行分析",
                "4. 解读结果并生成报告",
                "5. 使用 ws_write 保存报告"
            ]
        # General tasks
        else:
            steps = [
                "1. 理解需求，明确目标",
                "2. 收集必要信息",
                "3. 执行核心操作",
                "4. 验证结果",
                "5. 输出最终回答"
            ]

        plan = f"需求: {user_input[:80]}\n\n执行计划:\n" + "\n".join(steps)

        # Add workspace context
        if state.files_created:
            plan += f"\n\n已有文件: {', '.join(state.files_created)}"

        # Add available tools summary for LLM context
        if tool_names:
            plan += f"\n可用工具: {', '.join(sorted(tool_names))}"

        return plan

    def _self_reflect(self, state: AgentState, user_input: str, tool_results: list) -> str:
        """
        Self-reflection after tool execution.
        Evaluates progress, identifies issues, and suggests next steps.
        """
        if not tool_results:
            return ""

        last = tool_results[-1]
        tool = last["name"]
        result = last["result"]
        summary = last["summary"]
        is_success = isinstance(result, dict) and result.get("success", False)
        error = result.get("error", "") if isinstance(result, dict) else ""

        lines = []

        # 1. Evaluate result quality
        if is_success:
            if "write" in tool:
                lines.append(f"✓ 写入成功: {summary[:80]}")
            elif "read" in tool:
                lines.append(f"✓ 读取成功: {summary[:80]}")
            elif "list" in tool:
                items_count = len(result.get("items", [])) if isinstance(result, dict) else 0
                lines.append(f"✓ 目录扫描: {items_count} 个项目")
            elif "executor" in tool or "shell" in tool:
                stdout = (result.get("stdout", "") or "").strip()
                if stdout:
                    lines.append(f"✓ 执行成功: {stdout[:100]}")
                else:
                    lines.append("✓ 执行成功 (无输出)")
            elif "search" in tool:
                lines.append(f"✓ 搜索完成: {summary[:80]}")
            else:
                lines.append(f"✓ 成功: {summary[:80]}")
        else:
            lines.append(f"✗ 失败 [{tool}]: {error[:100]}")
            # Error analysis
            err_analysis = self._analyze_error(error, state)
            lines.append(f"  建议: {err_analysis[:100]}")

        # 2. Progress assessment
        total_tools = len(state.tool_results)
        success_count = sum(1 for tr in state.tool_results
                           if isinstance(tr["result"], dict) and tr["result"].get("success", False))
        lines.append(f"进度: {success_count}/{total_tools} 成功 | 迭代 {state.iterations}/{state.max_iterations}")

        # 3. Context awareness - what's been created/read
        if state.files_created:
            lines.append(f"已创建: {', '.join(state.files_created[-3:])}")

        # 4. Next step suggestion
        if not is_success and "not found" in error.lower():
            lines.append("下一步: 先用 ws_list 检查目录，确认文件存在")
        elif "write" in tool and is_success:
            lines.append("下一步: 验证写入内容，或执行下一个任务")
        elif "executor" in tool and not is_success:
            lines.append("下一步: 分析代码错误，修复后重试")
        elif "read" in tool and is_success:
            lines.append("下一步: 基于读取内容，继续分析或操作")

        # 5. Check if we're stuck (same error repeating)
        recent_errors = [tr for tr in state.tool_results[-3:]
                        if isinstance(tr["result"], dict) and not tr["result"].get("success")]
        if len(recent_errors) >= 2:
            lines.append("⚠ 多次失败，考虑换个方法")

        return "\n".join(lines)

    def _init_context_file(self, user_input: str) -> str:
        """Create or update CONTEXT.md in workspace for this task.
        Returns the content for injection into system prompt."""
        try:
            from core.state import get_workspace
            from core.timezone import now_ts
            ws = get_workspace()
            if not ws:
                return ""
            ws.mkdir(parents=True, exist_ok=True)
            ctx_path = ws / "CONTEXT.md"

            now = datetime.now(timezone(timedelta(hours=8)))
            timestamp = now.strftime("%Y-%m-%d %H:%M")

            if ctx_path.exists():
                # Existing context — read and append task
                existing = ctx_path.read_text(encoding="utf-8", errors="replace")
                entry = f"\n\n## 新任务 ({timestamp})\n**需求**: {user_input[:200]}\n"
                content = existing + entry
            else:
                # New context file
                content = (
                    f"# MoCobe Task Context\n\n"
                    f"## 任务信息\n"
                    f"- **创建时间**: {timestamp}\n"
                    f"- **需求**: {user_input[:200]}\n\n"
                    f"## 创建的文件\n"
                    f"(执行过程中自动记录)\n\n"
                    f"## 执行日志\n"
                    f"(执行过程中自动记录)\n\n"
                    f"## 决策记录\n"
                    f"(关键决策自动记录)\n"
                )

            ctx_path.write_text(content, encoding="utf-8")
            return content
        except Exception:
            return ""

    def _update_context_file(self, action: str, detail: str):
        """Append an entry to CONTEXT.md during execution."""
        try:
            from core.state import get_workspace
            from core.timezone import now_ts
            ws = get_workspace()
            if not ws:
                return
            ctx_path = ws / "CONTEXT.md"
            if not ctx_path.exists():
                return
            now = datetime.now(timezone(timedelta(hours=8)))
            timestamp = now.strftime("%H:%M:%S")
            entry = f"\n- `[{timestamp}]` **{action}**: {detail[:200]}"
            with open(ctx_path, "a", encoding="utf-8") as f:
                f.write(entry)
        except Exception:
            pass

    def _get_chain_hints(self, user_input: str) -> str:
        """Get tool chain hints from cross-conversation experience."""
        try:
            from core.experience import experience_store
            hints = experience_store.get_chain_hints(user_input)
            if hints:
                return "基于历史经验，推荐工具链:\n" + "\n".join(f"- {h}" for h in hints)
        except Exception:
            pass
        return ""

    def _record_chain(self, state: AgentState, user_input: str):
        """Record the tool chain used in this conversation for future learning."""
        if len(state.tool_results) < 2:
            return
        try:
            from core.experience import experience_store
            tools_used = [tr["tool"] for tr in state.tool_results]
            success = all(
                isinstance(tr["result"], dict) and tr["result"].get("success", False)
                for tr in state.tool_results
            )
            experience_store.record_tool_chain(tools_used, user_input, success)
        except Exception:
            pass

    def _build_thinking(self, state, user_input, tools_eff):
        """Build meaningful thinking with explicit planning and self-reflection."""
        tool_count = len(state.tool_results)
        has_errors = state.error_count > 0

        # First iteration: generate explicit plan
        if state.iterations == 1:
            # First iteration: let the model's actual response be the plan
            # Show task analysis as the initial thinking
            complexity = self._assess_complexity(user_input)
            tool_names = sorted(set(t['function']['name'] for t in tools_eff)) if tools_eff else []
            plan = f"任务: {user_input[:120]}\n复杂度: {complexity}\n可用工具: {', '.join(tool_names[:10])}"
            if state.files_created:
                plan += f"\n已有文件: {', '.join(state.files_created)}"
            state.add_reasoning("plan", plan)
            return plan

        # Error recovery
        if has_errors:
            last_err = ""
            for s in reversed(state.reasoning_trace):
                if s.step_type == "error":
                    last_err = s.content[:60]
                    break
            return f"第{state.error_count}次重试 - 上次错误: {last_err}"

        # After tool execution: self-reflect + summarize + next step
        if state.tool_results:
            last = state.tool_results[-1]
            summary = _summarize_result(last["result"])
            is_success = isinstance(last["result"], dict) and last["result"].get("success", False)

            lines = [f"步骤{state.iterations}: {last['tool']} -> {summary}"]

            # File memory context
            if state.files_created:
                lines.append(f"已创建文件: {', '.join(state.files_created[-3:])}")

            # Self-reflection on progress
            if state.iterations >= 2:
                success_count = sum(1 for tr in state.tool_results
                                   if isinstance(tr["result"], dict) and tr["result"].get("success", False))
                fail_count = len(state.tool_results) - success_count
                if fail_count > 0:
                    lines.append(f"反思: {success_count} 次成功, {fail_count} 次失败")
                    if fail_count >= 2:
                        lines.append("警告: 多次失败，需要调整策略")
                elif success_count >= 3:
                    lines.append(f"反思: 进展顺利，已完成 {success_count} 步")

            # Suggest next action
            if "write" in last["tool"] and is_success:
                lines.append("下一步: 验证文件是否正确")
            elif "read" in last["tool"] and is_success:
                lines.append("下一步: 分析内容并决定操作")
            elif "list" in last["tool"] and is_success:
                lines.append("下一步: 根据目录结构决定操作")
            elif "executor" in last["tool"]:
                if is_success:
                    lines.append("代码执行成功，准备输出结果")
                else:
                    lines.append("代码执行失败，需要修复")
                    # Provide specific error context
                    err = last["result"].get("stderr", "")[:100] if isinstance(last["result"], dict) else ""
                    if err:
                        lines.append(f"错误信息: {err}")

            return "\n".join(lines)

        return f"步骤{state.iterations}: 继续处理"

    async def run(self, user_input: str, state: AgentState = None, images: list[str] = None) -> AgentState:
        if state is None:
            state = AgentState(max_iterations=15)

        clean_input, activated_skill = self._extract_skill_activation(user_input)
        messages, tools_eff, adapter = self._prepare(state, images, clean_input)
        if activated_skill and activated_skill.system_prompt and state.messages:
            for m in state.messages:
                if m.role == "system":
                    m.content += f"\n\n## 用户显式激活技能: {activated_skill.name}\n{activated_skill.system_prompt}"
                    break
        if state.messages and state.messages[-1].role == "user":
            state.messages[-1].content = clean_input

        consecutive_failures = 0

        while state.iterations < state.max_iterations and not state.is_complete:
            state.iterations += 1
            state.add_reasoning("think", self._build_thinking(state, user_input, tools_eff))

            try:
                response = await _call_with_retry(
                    lambda: model_registry.chat_stream_collected(
                        messages=list(state.messages),
                        model=self.model, provider=self.provider,
                        tools=tools_eff or None,
                        temperature=self.temperature, max_tokens=self.max_tokens,
                    )
                )

                if not adapter or not adapter.supports_tools:
                    response = tool_enhancer.enhance_response(response)

                if response.has_tool_calls:
                    if response.content:
                        state.add_reasoning("think", response.content)
                    state.messages.append(ModelMessage(role="assistant", content=response.content, tool_calls=response.tool_calls))
                    if len(response.tool_calls) > 1:
                        results = await self._exec_tools_parallel(state, response.tool_calls, adapter)
                    else:
                        results = self._exec_tools(state, response.tool_calls, adapter)

                    # Self-reflection after tool execution
                    if results:
                        reflection = self._self_reflect(state, user_input, results)
                        if reflection:
                            state.add_reasoning("think", f"[自反思]\n{reflection}")

                        # Track consecutive failures
                        any_failed = any(
                            isinstance(r["result"], dict) and not r["result"].get("success")
                            for r in results
                        )
                        if any_failed:
                            consecutive_failures += 1
                        else:
                            consecutive_failures = 0

                        # Strategy adjustment if stuck
                        if consecutive_failures >= 2:
                            adaptive_msg = (
                                "已连续失败多次。请调整策略:\n"
                                "1. 先用 ws_list 确认工作区状态\n"
                                "2. 简化方案，分步执行\n"
                                "3. 如果是路径问题，使用相对路径"
                            )
                            state.messages.append(ModelMessage(role="user", content=adaptive_msg))
                            consecutive_failures = 0  # Reset after adjustment
                else:
                    state.final_answer = response.content
                    state.is_complete = True
                    state.messages.append(ModelMessage(role="assistant", content=response.content))
                    state.add_reasoning("answer", response.content[:300])

            except Exception as e:
                state.error_count += 1
                error_str = str(e)
                state.add_reasoning("error", error_str)
                logger.error(f"Agent error (iter {state.iterations}): {e}")

                # Layer 5: Reactive compact — if prompt-too-long, aggressively compress and retry
                if "prompt" in error_str.lower() and "too long" in error_str.lower():
                    from core.context_compression import reactive_compact
                    compressed, action = reactive_compact(list(state.messages))
                    if action:
                        state.messages = compressed
                        state.add_reasoning("think", f"[紧急压缩] {action}")
                        continue  # Retry with compressed context

                # Model fallback — if rate limit / model error, switch to fallback provider
                if any(k in error_str.lower() for k in ['rate', 'limit', '429', '503', 'overloaded', 'unavailable']):
                    fallback_adapter, fallback_name = self._resolve_fallback_provider(self.provider or "")
                    if fallback_adapter:
                        old_provider = self.provider
                        self.provider = fallback_name
                        state.add_reasoning("think", f"[模型降级] {old_provider} → {fallback_name} (API限流/不可用)")
                        logger.info(f"Fallback: {old_provider} -> {fallback_name}")
                        continue  # Retry with fallback model

                # Smart retry: analyze error and suggest fix
                if state.error_count >= 3 or not state.tool_results:
                    if state.tool_results:
                        state.final_answer = self._build_fallback_answer(state, error_str)
                    else:
                        state.final_answer = f"Error: {e}"
                    state.is_complete = True
                    break

                # Generate smart retry message based on error analysis
                retry_hint = self._analyze_error(error_str, state)
                state.messages.append(ModelMessage(role="user", content=retry_hint))

        if not state.is_complete:
            state.final_answer = self._build_fallback_answer(state, "达到最大迭代次数")
            state.is_complete = True

        # Final summary + record tool chain
        if state.tool_results:
            total = len(state.tool_results)
            success = sum(1 for tr in state.tool_results
                         if isinstance(tr["result"], dict) and tr["result"].get("success", False))
            state.add_reasoning("think", f"[任务总结] 工具调用 {total} 次 ({success} 成功), 迭代 {state.iterations} 次")
        self._record_chain(state, user_input)

        return state

    def _build_fallback_answer(self, state, reason):
        """Build a useful answer from tool results and file memory."""
        lines = []

        files_created = []
        files_read_content = []
        exec_outputs = []
        other_ops = []

        # Collect from tool results
        for tr in state.tool_results:
            r = tr["result"]
            tool = tr["tool"]
            if isinstance(r, dict):
                if r.get("success") and r.get("path") and ("write" in tool or "mkdir" in tool):
                    size = r.get("size", "")
                    entry = f"{r['path']}" + (f" ({size})" if size else "")
                    if entry not in files_created:
                        files_created.append(entry)
                elif r.get("success") and r.get("content"):
                    files_read_content.append({"path": r.get("path", ""), "content": r["content"][:300]})
                elif r.get("success") and r.get("stdout"):
                    exec_outputs.append(r["stdout"][:300])
                elif r.get("success"):
                    other_ops.append(f"{tool}: done")
                elif r.get("error"):
                    other_ops.append(f"{tool}: {r['error'][:60]}")

        # Add from file memory (files that might not be in tool_results)
        for f in state.files_created:
            entry = f
            if not any(f in e for e in files_created):
                files_created.append(f)

        if files_created:
            lines.append("**Created files:**")
            for f in files_created:
                lines.append(f"  - {f}")

        if exec_outputs:
            lines.append("\n**Execution output:**")
            for o in exec_outputs:
                lines.append(f"```\n{o}\n```")

        if files_read_content:
            lines.append("\n**File contents:**")
            for fr in files_read_content:
                lines.append(f"\n**{fr['path']}:**")
                lines.append(f"```\n{fr['content']}\n```")

        if other_ops:
            lines.append("\n**Other operations:**")
            for o in other_ops:
                lines.append(f"  - {o}")

        if not lines:
            lines.append(f"Operation completed. ({reason})")

        return "\n".join(lines)

    def _ask_user(self, conv_id: str, question: str, options: list[str] = None, allow_custom: bool = True) -> str:
        """
        Ask the user a question during agent execution.
        Yields a 'question' event and blocks until the user answers.
        Returns the user's answer as a string.

        Usage in run_stream:
            answer = self._ask_user(conv_id, "Which approach?", ["Option A", "Option B"])
        """
        # Create a threading event for synchronization
        evt = threading.Event()
        answer_holder = {"answer": ""}

        _question_registry[conv_id] = {
            "event": evt,
            "answer": answer_holder,
            "question": question,
            "options": options or [],
        }

        # This will be intercepted by the SSE generator
        # We yield it as a special event type
        self._pending_question = {
            "type": "question",
            "question": question,
            "options": options or [],
            "allow_custom": allow_custom,
        }

        # Block until user answers (or timeout after 2 minutes)
        evt.wait(timeout=120)

        # Clean up
        _question_registry.pop(conv_id, None)
        answer = answer_holder.get("answer", "")
        self._pending_question = None

        return answer

    @staticmethod
    def submit_answer(conv_id: str, answer: str):
        """Submit user's answer to a pending question. Called from API endpoint."""
        entry = _question_registry.get(conv_id)
        if entry:
            entry["answer"]["answer"] = answer
            entry["event"].set()

    def _extract_skill_activation(self, user_input: str) -> tuple[str, object]:
        """Extract [技能:xxx] prefix and return (cleaned_input, skill_or_None)."""
        if user_input and user_input.startswith('[技能:'):
            try:
                from skills.manager import skill_manager
                end = user_input.index(']')
                if end > 4:  # "[技能:" is 4 chars
                    skill_name = user_input[4:end]  # skip "[技能:"
                    skill = skill_manager.get_skill(skill_name)
                    cleaned = user_input[end+1:].strip()
                    return cleaned, skill
            except Exception:
                pass
        return user_input, None

    async def run_stream(self, user_input: str, state: AgentState = None, images: list[str] = None) -> AsyncIterator[dict]:
        """Streaming agent loop with explicit planning, self-reflection, and adaptive tool chains."""
        if state is None:
            state = AgentState(max_iterations=15)

        # Start structured session logger
        session_log = None
        try:
            from core.session_logger import SessionLogger
            session_log = SessionLogger(user_input, model=self.model or "", agent_name=self.AGENT_NAME)
            session_log.start()
        except Exception:
            pass

        # Extract skill activation BEFORE preparing messages
        clean_input, activated_skill = self._extract_skill_activation(user_input)
        if activated_skill:
            yield {"type": "thinking", "content": f"[技能激活] {activated_skill.name}: {activated_skill.description}", "iteration": 0}

            # Deploy skill template files to workspace
            from skills.manager import skill_manager
            if getattr(activated_skill, 'has_files', False):
                deployed = skill_manager.deploy_skill_files(activated_skill.name)
                if deployed:
                    yield {"type": "thinking", "content": f"[技能文件部署] 已部署 {len(deployed)} 个文件: {', '.join(deployed)}", "iteration": 0}
                    self._update_context_file("技能文件部署", f"{activated_skill.name}: {', '.join(deployed)}")

            # Apply skill's allowed_tools — grant permissions for declared tools
            allowed = skill_manager.get_allowed_tools(activated_skill.name)
            if allowed:
                yield {"type": "thinking", "content": f"[技能工具授权] {', '.join(allowed)}", "iteration": 0}

            # Apply skill's model override
            model_override = skill_manager.get_model_override(activated_skill.name)
            if model_override:
                old_model = self.model
                self.model = model_override
                yield {"type": "thinking", "content": f"[模型切换] {old_model} → {model_override}", "iteration": 0}

            # Apply skill's effort override
            effort = skill_manager.get_effort_override(activated_skill.name)
            if effort:
                effort_temps = {"low": 0.2, "medium": 0.5, "high": 0.8, "max": 1.0}
                if effort in effort_temps:
                    self.temperature = effort_temps[effort]

        messages, tools_eff, adapter = self._prepare(state, images, clean_input)

        # Inject activated skill prompt with variable substitution
        if activated_skill and state.messages:
            from skills.manager import skill_manager
            # Use enhanced prompt with variable substitution and shell execution
            enhanced_prompt = skill_manager.get_skill_prompt_for(
                activated_skill.name, args=clean_input
            )
            if enhanced_prompt:
                for m in state.messages:
                    if m.role == "system":
                        m.content += f"\n\n## 用户显式激活技能: {activated_skill.name}\n{enhanced_prompt}"
                        break
        if state.messages and state.messages[-1].role == "user":
            state.messages[-1].content = clean_input

        # Estimate total steps based on complexity
        complexity = self._assess_complexity(user_input)
        estimated_steps = {"simple": 2, "medium": 4, "complex": 7}.get(complexity, 4)
        start_time = time.time()

        # Track tool chain dependencies
        chain_context = {
            "plan_steps": [],
            "completed_steps": [],
            "pending_verification": [],
            "consecutive_failures": 0,
            "strategy_adjusted": False,
        }

        while state.iterations < state.max_iterations and not state.is_complete:
            state.iterations += 1

            # Yield progress
            progress = min(state.iterations / estimated_steps * 100, 95)
            elapsed = time.time() - start_time
            if state.iterations > 1 and elapsed > 2:
                eta = elapsed / (state.iterations - 1) * (estimated_steps - state.iterations)
                eta_str = f"{int(eta)}s" if eta < 60 else f"{int(eta/60)}m{int(eta%60)}s"
            else:
                eta_str = "..."
            yield {"type": "progress", "current": state.iterations, "total": estimated_steps, "percent": int(progress), "eta": eta_str}

            # Yield thinking step (includes planning and self-reflection)
            thinking = self._build_thinking(state, user_input, tools_eff)
            yield {"type": "thinking", "content": thinking, "iteration": state.iterations}

            try:
                content_buf = ""
                tc_buf = []

                # ---- Streaming tool execution ----
                # Collect tool calls as they stream in, execute as soon as complete
                async for chunk in model_registry.chat_stream_chunks(
                    messages=list(state.messages),
                    model=self.model, provider=self.provider,
                    tools=tools_eff or None,
                    temperature=self.temperature, max_tokens=self.max_tokens,
                ):
                    if chunk.delta_content:
                        content_buf += chunk.delta_content
                        yield {"type": "content", "content": chunk.delta_content}
                    if chunk.delta_tool_call:
                        tc_buf.append(chunk.delta_tool_call)
                    if chunk.finish_reason:
                        pass

                if tc_buf:
                    # Tool calls received — the model's content_buf IS its real thinking
                    if content_buf:
                        state.add_reasoning("think", content_buf)
                        yield {"type": "thinking", "content": content_buf, "iteration": state.iterations}
                    state.messages.append(ModelMessage(role="assistant", content=content_buf, tool_calls=tc_buf))

                    # Yield all tool calls to frontend immediately
                    for tc in tc_buf:
                        evt = {"type": "tool_call", "id": tc.get("id", ""), "name": tc["function"]["name"], "args": tc["function"]["arguments"]}
                        yield evt
                        if session_log: session_log.log_event(evt)

                    # Execute tools (parallel for read-only, sequential for write)
                    if len(tc_buf) > 1:
                        results = await self._exec_tools_parallel(state, tc_buf, adapter)
                    else:
                        results = self._exec_tools(state, tc_buf, adapter)

                    for r in results:
                        evt = {"type": "tool_result", "name": r["name"], "result": r["result"]}
                        yield evt
                        if session_log: session_log.log_event(evt)

                    # === Self-Reflection After Tool Execution ===
                    reflection = self._self_reflect(state, user_input, results)
                    if reflection:
                        yield {"type": "thinking", "content": f"[自我反思]\n{reflection}", "iteration": state.iterations}

                    # === Verification Nudge ===
                    # If 3+ writes completed without any read-back, nudge the model to verify
                    write_count = sum(1 for tr in state.tool_results
                                      if "write" in tr.get("tool", "") and
                                      isinstance(tr.get("result"), dict) and tr["result"].get("success"))
                    read_after_write = sum(1 for tr in state.tool_results[-3:]
                                           if "read" in tr.get("tool", ""))
                    if write_count >= 2 and read_after_write == 0:
                        state.messages.append(ModelMessage(
                            role="user",
                            content="[System] You have completed multiple write operations without reading back to verify. Please read the most recently written file to confirm it is correct before proceeding."
                        ))

                    # Track consecutive failures for strategy adjustment
                    any_failed = any(
                        isinstance(r["result"], dict) and not r["result"].get("success")
                        for r in results
                    )
                    if any_failed:
                        chain_context["consecutive_failures"] += 1
                    else:
                        chain_context["consecutive_failures"] = 0

                    # ---- Failure Auto-Retry with Strategy Switch ----
                    if chain_context["consecutive_failures"] >= 3 and not chain_context["strategy_adjusted"]:
                        # Drop temperature for more precision
                        old_temp = self.temperature
                        self.temperature = max(0.1, self.temperature - 0.2)
                        yield {"type": "thinking", "content": f"[自动调优] 连续失败 {chain_context['consecutive_failures']} 次，温度 {old_temp:.1f} → {self.temperature:.1f}，提升精确度", "iteration": state.iterations}

                    # If stuck in failures, inject adaptive guidance
                    if chain_context["consecutive_failures"] >= 2 and not chain_context["strategy_adjusted"]:
                        chain_context["strategy_adjusted"] = True
                        adaptive_msg = (
                            "已连续失败多次。请调整策略:\n"
                            "1. 先用 ws_list 确认工作区状态\n"
                            "2. 如果代码执行失败，先用 ws_read 查看错误详情\n"
                            "3. 简化方案，分步执行\n"
                            "4. 如果是文件路径问题，检查是否使用了正确的相对路径"
                        )
                        state.messages.append(ModelMessage(role="user", content=adaptive_msg))
                        yield {"type": "thinking", "content": f"[策略调整]\n{adaptive_msg}", "iteration": state.iterations}

                    # Post-execution: update progress tracking
                    completed_tools = [tr["tool"] for tr in state.tool_results[-3:]]
                    summaries = [f"{r['name']}: {r['summary']}" for r in results]
                    post_think = " -> ".join(summaries)

                    # Add progress context
                    total_success = sum(1 for tr in state.tool_results
                                       if isinstance(tr["result"], dict) and tr["result"].get("success", False))
                    post_think += f"\n总体: {total_success}/{len(state.tool_results)} 成功 | 迭代 {state.iterations}/{state.max_iterations}"
                    yield {"type": "thinking", "content": post_think, "iteration": state.iterations}
                else:
                    # Final answer
                    state.final_answer = content_buf
                    state.is_complete = True
                    state.messages.append(ModelMessage(role="assistant", content=content_buf))
                    state.add_reasoning("answer", content_buf[:300])

            except Exception as e:
                state.error_count += 1
                error_str = str(e)
                state.add_reasoning("error", error_str)
                yield {"type": "error", "error": error_str}
                logger.error(f"Stream error (iter {state.iterations}): {e}")

                # Model fallback on rate limit / model errors
                if any(k in error_str.lower() for k in ['rate', 'limit', '429', '503', 'overloaded', 'unavailable']):
                    fallback_adapter, fallback_name = self._resolve_fallback_provider(self.provider or "")
                    if fallback_adapter:
                        old_provider = self.provider
                        self.provider = fallback_name
                        yield {"type": "thinking", "content": f"[模型降级] {old_provider} → {fallback_name}", "iteration": state.iterations}
                        continue

                if state.tool_results:
                    fallback = self._build_fallback_answer(state, error_str)
                    state.final_answer = fallback
                    state.is_complete = True
                    yield {"type": "content", "content": "\n\n" + fallback}
                    break
                elif state.error_count >= 3:
                    state.final_answer = f"遇到重复错误: {e}"
                    state.is_complete = True
                    break

        # Final self-reflection summary
        elapsed = time.time() - start_time
        if state.tool_results:
            total = len(state.tool_results)
            success = sum(1 for tr in state.tool_results
                         if isinstance(tr["result"], dict) and tr["result"].get("success", False))
            final_reflect = (
                f"[任务完成总结]\n"
                f"工具调用: {total} 次 ({success} 成功, {total - success} 失败)\n"
                f"迭代次数: {state.iterations}\n"
                f"耗时: {elapsed:.1f}s\n"
                f"文件创建: {len(state.files_created)} 个"
            )
            yield {"type": "thinking", "content": final_reflect, "iteration": state.iterations}

        # Record tool chain for cross-conversation learning
        self._record_chain(state, user_input)

        # Chain-of-Verification (CoVe): verify answer before finalizing
        if state.final_answer:
            verified = self._verify_answer(user_input, state.final_answer, state)
            if verified != state.final_answer:
                state.final_answer = verified
                yield {"type": "thinking", "content": "[CoVe 验证] 回答已修正", "iteration": state.iterations}

        # Agent metrics in the done event
        total_tools = len(state.tool_results)
        success_tools = sum(1 for tr in state.tool_results
                           if isinstance(tr["result"], dict) and tr["result"].get("success", False))
        answer_length = len(state.final_answer or "")

        # Tool chain summary for metrics
        tool_chain = [tr["tool"] for tr in state.tool_results]

        # Finalize session logger
        if session_log:
            try:
                session_log.finish(answer=state.final_answer or "")
            except Exception:
                pass

        # Trigger evolution engine if enough sessions accumulated
        try:
            from core.evolution import should_evolve, run_evolution
            if should_evolve():
                threading.Thread(target=run_evolution, daemon=True).start()
        except Exception:
            pass

        # Reflexion: generate reflection if session had issues
        try:
            from core.evolution import _is_session_successful, _classify_task, generate_reflection_from_session, store_reflection
            tool_summary = [
                f"{tr['tool']}({'ERR' if tr.get('error') else 'OK'})"
                for tr in state.tool_results
            ]
            session_meta = {
                "prompt": user_input,
                "answer_length": answer_length,
                "error": "",
                "tool_summary": tool_summary,
                "files_written": state.files_created,
            }
            if not _is_session_successful(session_meta):
                reflection = generate_reflection_from_session(session_meta)
                if reflection:
                    task_type = _classify_task(user_input)
                    tools = [tr["tool"] for tr in state.tool_results]
                    store_reflection(user_input, task_type, reflection, tools)
        except Exception:
            pass

        yield {
            "type": "done",
            "answer": state.final_answer,
            "state": state.to_dict(),
            "metrics": {
                "elapsed_seconds": round(elapsed, 1),
                "iterations": state.iterations,
                "tools_called": total_tools,
                "tools_succeeded": success_tools,
                "tools_failed": total_tools - success_tools,
                "tool_success_rate": f"{success_tools/total_tools*100:.0f}%" if total_tools else "N/A",
                "files_created": len(state.files_created),
                "answer_length": answer_length,
                "temperature_used": self.temperature,
                "complexity": complexity,
                "tool_chain": tool_chain,
            },
        }
