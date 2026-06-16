"""
Agent Router - Intelligent task routing to the best agent.
Uses LLM-based intent detection with fallback heuristics.
"""
import json
import re
import logging
from typing import AsyncIterator

from models.base_adapter import ModelMessage
from models.registry import model_registry
from agents.base import AgentState
from agents.specialized import AGENT_REGISTRY

logger = logging.getLogger(__name__)

# Keyword-based quick routing (fast path, no LLM call)
# Higher weight = stronger signal. Weight 2 = primary keyword, weight 1 = secondary.
KEYWORD_ROUTES = {
    "code": {
        "code": 2, "program": 2, "function": 2, "implement": 2, "debug": 2, "bug": 2,
        "python": 2, "javascript": 2, "java": 2, "rust": 2, "go": 2, "typescript": 2,
        "compile": 2, "execute": 2, "run code": 2, "algorithm": 2,
        "class": 1, "variable": 1, "loop": 1, "api": 1, "endpoint": 1, "database": 1, "sql": 1,
        "test": 1, "fix": 1, "error": 1,
        "代码": 2, "编程": 2, "程序": 2, "函数": 2, "实现": 2, "调试": 2, "错误": 2,
        "编译": 2, "运行": 2, "执行": 2, "算法": 2, "修复": 2, "变量": 1,
        "循环": 1, "接口": 1, "数据库": 1, "开发": 1, "写代码": 2, "写程序": 2,
    },
    "search": {
        "search": 2, "find": 1, "look up": 2, "what is": 2, "who is": 2, "how to": 1,
        "latest": 2, "news": 2, "current": 1, "weather": 2, "stock": 2, "price": 1,
        "research": 2, "information about": 2, "tell me about": 1,
        "搜索": 2, "查找": 2, "查一下": 2, "什么是": 2, "谁是": 2, "怎么": 1,
        "最新": 2, "新闻": 2, "天气": 2, "股价": 2, "价格": 1, "资讯": 2,
        "研究": 2, "了解": 1, "告诉我": 1, "帮我查": 2,
    },
    "file": {
        "file": 1, "directory": 2, "folder": 2, "read file": 2, "write file": 2,
        "save file": 2, "delete file": 2, "move": 1, "copy": 1, "rename": 2,
        "organize": 2, "scan": 1, "csv": 1, "json": 1, "yaml": 1,
        "文件": 2, "目录": 2, "文件夹": 2, "读取": 1, "写入": 1, "保存": 1,
        "删除": 1, "移动": 1, "复制": 1, "重命名": 2, "路径": 2, "扫描": 1,
        "文档": 2, "整理": 2,
    },
    "analysis": {
        "analyze": 2, "analyse": 2, "data": 2, "statistics": 2, "calculate": 2,
        "compare": 2, "evaluate": 2, "assess": 2, "metric": 2, "trend": 2,
        "pattern": 2, "summarize": 2, "summary": 1, "report": 2, "chart": 2,
        "graph": 2, "table": 1,
        "分析": 2, "数据": 2, "统计": 2, "计算": 2, "比较": 2, "评估": 2,
        "总结": 2, "报告": 2, "图表": 2, "趋势": 2, "模式": 1, "表格": 1,
    },
    "creative": {
        "story": 2, "poem": 2, "article": 2, "essay": 2, "blog": 2,
        "creative": 2, "brainstorm": 2, "idea": 1, "draft": 2, "compose": 2,
        "script": 2, "translate": 2, "rewrite": 2, "proofread": 2, "tone": 1,
        "文章": 2, "故事": 2, "诗": 2, "博客": 2, "创意": 2,
        "头脑风暴": 2, "草稿": 2, "撰写": 2, "翻译": 2, "改写": 2,
        "编辑": 1, "校对": 2, "风格": 1, "写作": 2, "文案": 2,
    },
}


class AgentRouter:
    """Routes user requests to the most appropriate agent."""

    def __init__(self):
        self.agents = {}
        self._initialize_agents()

    def _initialize_agents(self):
        """Initialize all available agents."""
        for name, agent_class in AGENT_REGISTRY.items():
            self.agents[name] = agent_class()
        logger.info(f"Router initialized with agents: {list(self.agents.keys())}")

    def get_agent(self, name: str):
        """Get a specific agent by name."""
        return self.agents.get(name)

    def route_quick(self, user_input: str) -> str:
        """Fast weighted keyword routing (no LLM call)."""
        input_lower = user_input.lower()
        scores = {}

        for agent_name, keywords in KEYWORD_ROUTES.items():
            score = 0
            for kw, weight in keywords.items():
                if kw in input_lower:
                    score += weight
            if score > 0:
                scores[agent_name] = score

        if scores:
            best = max(scores, key=scores.get)
            # Only route if score is confident enough (>= 2)
            if scores[best] >= 2:
                return best

        # No confident match → use creative as default (most general)
        return "creative"

    async def route_llm(self, user_input: str, model: str = None, provider: str = None) -> tuple[str, str]:
        """
        LLM-based intelligent routing with nuanced intent detection.
        Returns (agent_name, reasoning).
        """
        agent_descriptions = "\n".join(
            f"- **{name}**: {agent.AGENT_DESCRIPTION}"
            for name, agent in self.agents.items()
        )

        routing_prompt = f"""You are an intelligent task router. Analyze the user's request and route it to the best specialist.

Available specialists:
{agent_descriptions}

User request: {user_input}

Routing rules:
1. If the request involves WRITING, RUNNING, DEBUGGING, or REVIEWING code → "code"
2. If the request involves SEARCHING for information, RESEARCHING a topic, or finding CURRENT data → "search"
3. If the request involves READING, WRITING, or MANAGING files and directories → "file"
4. If the request involves ANALYZING data, CALCULATING, COMPARING, or generating REPORTS → "analysis"
5. If the request involves CREATIVE writing, BRAINSTORMING, or CONTENT creation → "creative"
6. For general questions that don't fit above, use "code" (most versatile)

Respond with ONLY a JSON object:
{{"agent": "agent_name", "reason": "one-line explanation of why this agent was chosen"}}"""

        try:
            messages = [ModelMessage(role="user", content=routing_prompt)]
            response = model_registry.chat(
                messages=messages,
                model=model,
                provider=provider,
                temperature=0.1,
                max_tokens=200,
            )

            # Parse response
            content = response.content.strip()
            # Try to extract JSON
            json_match = re.search(r'\{[^}]+\}', content)
            if json_match:
                data = json.loads(json_match.group())
                agent_name = data.get("agent", "code")
                reasoning = data.get("reason", "")
                if agent_name in self.agents:
                    return agent_name, reasoning

        except Exception as e:
            logger.warning(f"LLM routing failed, falling back to keyword routing: {e}")

        # Fallback to keyword routing
        agent_name = self.route_quick(user_input)
        return agent_name, f"Keyword-based routing (LLM unavailable)"

    async def dispatch(
        self,
        user_input: str,
        agent_name: str = None,
        model: str = None,
        provider: str = None,
        state: AgentState = None,
        images: list[str] = None,
        auto_route: bool = True,
    ) -> AgentState:
        """
        Dispatch a request to an agent. If no agent specified, auto-route.
        """
        if agent_name and agent_name in self.agents:
            agent = self.agents[agent_name]
        elif auto_route:
            quick_result = self.route_quick(user_input)
            if quick_result != "creative":
                agent_name = quick_result
                agent = self.agents.get(agent_name, self.agents["code"])
            else:
                try:
                    agent_name, reasoning = await self.route_llm(user_input, model, provider)
                    agent = self.agents.get(agent_name, self.agents["creative"])
                except Exception:
                    agent_name = "creative"
                    agent = self.agents["creative"]
            logger.info(f"Routed to {agent_name}: {reasoning}")
        else:
            agent = self.agents["code"]

        if model:
            agent.model = model
        if provider:
            agent.provider = provider

        return await agent.run(user_input, state=state, images=images)

    async def dispatch_stream(
        self,
        user_input: str,
        agent_name: str = None,
        model: str = None,
        provider: str = None,
        state: AgentState = None,
        images: list[str] = None,
        auto_route: bool = True,
    ) -> AsyncIterator[dict]:
        """Streaming version of dispatch."""
        if agent_name and agent_name in self.agents:
            agent = self.agents[agent_name]
            routing_event = {"type": "routing", "agent": agent_name, "reason": "User specified"}
        elif auto_route:
            # Try weighted keyword routing first (fast, no API call)
            quick_result = self.route_quick(user_input)
            if quick_result != "creative":
                # Confident keyword match — use it directly
                agent_name = quick_result
                agent = self.agents.get(agent_name, self.agents["code"])
                routing_event = {"type": "routing", "agent": agent_name, "reason": f"Keyword match ({agent_name})"}
            else:
                # Ambiguous — try LLM routing, fallback to creative
                try:
                    agent_name, reasoning = await self.route_llm(user_input, model, provider)
                    agent = self.agents.get(agent_name, self.agents["creative"])
                    routing_event = {"type": "routing", "agent": agent_name, "reason": reasoning}
                except Exception:
                    agent_name = "creative"
                    agent = self.agents["creative"]
                    routing_event = {"type": "routing", "agent": "creative", "reason": "Default (ambiguous)"}
        else:
            agent = self.agents["code"]
            routing_event = {"type": "routing", "agent": "code", "reason": "Default"}

        yield routing_event

        if model:
            agent.model = model
        if provider:
            agent.provider = provider

        # Track agent collaboration info
        agent_info = {
            "name": agent_name,
            "description": agent.AGENT_DESCRIPTION,
            "tools": [t["function"]["name"] for t in agent.get_available_tools()],
        }
        yield {"type": "thinking", "content": f"[Agent 调度] {agent_name}: {agent.AGENT_DESCRIPTION}\n可用工具: {', '.join(agent_info['tools'][:8])}", "iteration": 0}

        async for event in agent.run_stream(user_input, state=state, images=images):
            yield event

    def list_agents(self) -> list[dict]:
        """List all available agents."""
        return [
            {
                "name": agent.AGENT_NAME,
                "description": agent.AGENT_DESCRIPTION,
            }
            for agent in self.agents.values()
        ]


# Global router
agent_router = AgentRouter()
