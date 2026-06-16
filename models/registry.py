"""
Model Registry - Fully dynamic model provider management.
All providers are configured from the frontend, no hardcoded mappings.
"""
import logging
from typing import AsyncIterator

from config import config, ModelProviderConfig
from .base_adapter import BaseModelAdapter, ModelMessage, ModelResponse, StreamChunk
from .openai_adapter import OpenAIAdapter, AnthropicAdapter

logger = logging.getLogger(__name__)


def get_adapter_class(provider_name: str) -> type:
    """Determine the adapter class from provider name."""
    name_lower = provider_name.lower()
    if name_lower == "anthropic":
        return AnthropicAdapter
    # All other providers use the OpenAI-compatible adapter (including MiMo)
    return OpenAIAdapter


class ModelRegistry:
    """Manages model adapters for all configured providers."""

    def __init__(self):
        self._adapters: dict[str, BaseModelAdapter] = {}

    def initialize(self):
        """Initialize adapters from config."""
        for name, provider_config in config.providers.items():
            self.register_provider(name, provider_config)
        count = len(self._adapters)
        logger.info(f"Model registry initialized with {count} provider(s): {list(self._adapters.keys())}")

    def register_provider(self, name: str, provider_config: ModelProviderConfig):
        """Register or update a model provider."""
        adapter_class = get_adapter_class(name)
        try:
            # Close existing adapter if any
            if name in self._adapters:
                self._adapters[name].close()

            adapter = adapter_class(
                provider_name=name,
                api_key=provider_config.api_key,
                api_base_url=provider_config.api_base_url,
                default_model=provider_config.default_model,
                supports_tools=provider_config.supports_tools,
                supports_vision=provider_config.supports_vision,
                supports_streaming=provider_config.supports_streaming,
            )
            self._adapters[name] = adapter
            logger.info(f"Registered provider: {name} (model={provider_config.default_model})")
        except Exception as e:
            logger.error(f"Failed to register provider {name}: {e}")

    def unregister_provider(self, name: str):
        """Remove a provider."""
        if name in self._adapters:
            self._adapters[name].close()
            del self._adapters[name]
            logger.info(f"Unregistered provider: {name}")

    def get_adapter(self, provider_name: str) -> BaseModelAdapter | None:
        return self._adapters.get(provider_name)

    def get_adapter_for_model(self, model_name: str) -> tuple[BaseModelAdapter, str]:
        """Find adapter for a model. Supports 'provider/model' format."""
        if "/" in model_name:
            provider, model = model_name.split("/", 1)
            adapter = self._adapters.get(provider)
            if adapter:
                return adapter, model

        for name, adapter in self._adapters.items():
            if model_name == adapter.default_model:
                return adapter, model_name

        if self._adapters:
            name = next(iter(self._adapters))
            return self._adapters[name], model_name

        raise ValueError(f"No adapter found for model: {model_name}")

    def chat(self, messages, model=None, provider=None, tools=None, **kwargs) -> ModelResponse:
        if provider:
            adapter = self._adapters.get(provider)
            if not adapter:
                raise ValueError(f"Provider not found: {provider}")
            return adapter.chat(messages, model=model, tools=tools, **kwargs)
        model = model or self._default_model()
        adapter, resolved = self.get_adapter_for_model(model)
        return adapter.chat(messages, model=resolved, tools=tools, **kwargs)

    async def chat_stream(self, messages, model=None, provider=None, tools=None, **kwargs) -> AsyncIterator[StreamChunk]:
        if provider:
            adapter = self._adapters.get(provider)
            if not adapter:
                raise ValueError(f"Provider not found: {provider}")
            async for chunk in adapter.chat_stream(messages, model=model, tools=tools, **kwargs):
                yield chunk
            return
        model = model or self._default_model()
        adapter, resolved = self.get_adapter_for_model(model)
        async for chunk in adapter.chat_stream(messages, model=resolved, tools=tools, **kwargs):
            yield chunk

    async def chat_stream_collected(self, messages, model=None, provider=None, tools=None, **kwargs) -> ModelResponse:
        content = ""
        tool_calls = []
        finish_reason = None
        usage = {}
        async for chunk in self.chat_stream(messages, model=model, provider=provider, tools=tools, **kwargs):
            if chunk.delta_content:
                content += chunk.delta_content
            if chunk.delta_tool_call:
                tool_calls.append(chunk.delta_tool_call)
            if chunk.finish_reason:
                finish_reason = chunk.finish_reason
            if chunk.usage:
                usage = chunk.usage
        return ModelResponse(content=content, tool_calls=tool_calls, finish_reason=finish_reason or "stop", usage=usage, model=model or self._default_model(), provider=provider or "")

    async def chat_stream_chunks(self, messages, model=None, provider=None, tools=None, **kwargs) -> AsyncIterator[StreamChunk]:
        async for chunk in self.chat_stream(messages, model=model, provider=provider, tools=tools, **kwargs):
            yield chunk

    def _default_model(self) -> str:
        if self._adapters:
            first = next(iter(self._adapters))
            return self._adapters[first].default_model
        return ""

    def list_providers(self) -> list[dict]:
        result = []
        for name, adapter in self._adapters.items():
            result.append({
                "name": name,
                "default_model": adapter.default_model,
                "supports_tools": adapter.supports_tools,
                "supports_vision": adapter.supports_vision,
                "supports_streaming": adapter.supports_streaming,
                "api_base_url": adapter.api_base_url,
            })
        return result

    def close(self):
        for adapter in self._adapters.values():
            adapter.close()


# Global model registry
model_registry = ModelRegistry()
