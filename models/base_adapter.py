"""
Base Model Adapter - Unified interface for all LLM providers.
Every model adapter implements this interface, ensuring consistent behavior.
"""
import json
import logging
from abc import ABC, abstractmethod
from typing import AsyncIterator
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)


@dataclass
class ModelMessage:
    """Standardized message format across all providers."""
    role: str  # system, user, assistant, tool
    content: str | list | None = None
    name: str | None = None
    tool_calls: list[dict] | None = None
    tool_call_id: str | None = None
    images: list[str] | None = None      # base64 or URLs
    videos: list[str | dict] | None = None  # URLs or {url, fps, media_resolution}
    audios: list[str | dict] | None = None  # base64/URLs or {data: ...}

    def to_dict(self) -> dict:
        d = {"role": self.role}
        if self.content is not None:
            d["content"] = self.content
        if self.name:
            d["name"] = self.name
        if self.tool_calls:
            d["tool_calls"] = self.tool_calls
        if self.tool_call_id:
            d["tool_call_id"] = self.tool_call_id
        return d


@dataclass
class ModelResponse:
    """Standardized response from any model provider."""
    content: str = ""
    tool_calls: list[dict] = field(default_factory=list)
    finish_reason: str = "stop"
    usage: dict = field(default_factory=dict)
    model: str = ""
    provider: str = ""
    reasoning: str | None = None  # For models that support chain-of-thought

    @property
    def has_tool_calls(self) -> bool:
        return bool(self.tool_calls)

    def get_tool_call(self, index: int = 0) -> dict | None:
        if index < len(self.tool_calls):
            return self.tool_calls[index]
        return None


@dataclass
class StreamChunk:
    """A chunk of streamed response."""
    delta_content: str = ""
    delta_tool_call: dict | None = None
    finish_reason: str | None = None
    usage: dict | None = None


class BaseModelAdapter(ABC):
    """
    Abstract base class for all model adapters.
    Provides a unified interface for chat completions with streaming and tool support.
    """

    def __init__(self, provider_name: str, api_key: str, api_base_url: str, default_model: str, **kwargs):
        self.provider_name = provider_name
        self.api_key = api_key
        self.api_base_url = api_base_url
        self.default_model = default_model
        self.supports_tools = kwargs.get("supports_tools", True)
        self.supports_vision = kwargs.get("supports_vision", False)
        self.supports_streaming = kwargs.get("supports_streaming", True)
        self._client = None

    @abstractmethod
    def chat(
        self,
        messages: list[ModelMessage],
        model: str = None,
        tools: list[dict] = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
        **kwargs,
    ) -> ModelResponse:
        """Send a chat completion request and return the full response."""
        pass

    @abstractmethod
    async def chat_stream(
        self,
        messages: list[ModelMessage],
        model: str = None,
        tools: list[dict] = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
        **kwargs,
    ) -> AsyncIterator[StreamChunk]:
        """Send a chat completion request and stream the response."""
        pass

    def get_model_name(self, model: str = None) -> str:
        return model or self.default_model

    def _convert_messages(self, messages: list[ModelMessage]) -> list[dict]:
        """Convert ModelMessage list to provider-specific format."""
        return [m.to_dict() for m in messages]

    def _parse_tool_calls(self, raw_tool_calls: list) -> list[dict]:
        """Parse tool calls from provider response into standardized format."""
        parsed = []
        for tc in raw_tool_calls or []:
            try:
                func = tc.get("function", {})
                arguments = func.get("arguments", "{}")
                if isinstance(arguments, str):
                    arguments = json.loads(arguments)
                parsed.append({
                    "id": tc.get("id", ""),
                    "type": "function",
                    "function": {
                        "name": func.get("name", ""),
                        "arguments": arguments,
                    },
                })
            except (json.JSONDecodeError, AttributeError) as e:
                logger.warning(f"Failed to parse tool call: {e}")
        return parsed

    def close(self):
        """Cleanup resources."""
        if self._client:
            try:
                self._client.close()
            except Exception:
                pass
