"""MoCobe Specialized Agents - Domain-specific expert agents."""
from .code_agent import CodeAgent, SearchAgent, FileAgent, AnalysisAgent, CreativeAgent

# Agent registry for dynamic discovery
AGENT_REGISTRY = {
    "code": CodeAgent,
    "search": SearchAgent,
    "file": FileAgent,
    "analysis": AnalysisAgent,
    "creative": CreativeAgent,
}

__all__ = ["AGENT_REGISTRY", "CodeAgent", "SearchAgent", "FileAgent", "AnalysisAgent", "CreativeAgent"]
