"""
OpenAI-Compatible Model Adapter
Handles MiMo, OpenAI, DeepSeek, and any OpenAI-compatible API.
Special handling for MiMo's tool call argument format differences.
"""
import json
import logging
from typing import AsyncIterator

from openai import OpenAI, AsyncOpenAI

from .base_adapter import BaseModelAdapter, ModelMessage, ModelResponse, StreamChunk

logger = logging.getLogger(__name__)


def _ensure_json_string(val) -> str:
    """Ensure a value is a JSON string (MiMo may return dict instead of string)."""
    if val is None:
        return "{}"
    if isinstance(val, str):
        return val
    if isinstance(val, dict):
        return json.dumps(val, ensure_ascii=False)
    return str(val)


def _parse_args(raw) -> dict:
    """Parse tool call arguments from any format (string or dict)."""
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except (json.JSONDecodeError, ValueError):
            return {}
    return {}


class OpenAIAdapter(BaseModelAdapter):
    """Adapter for OpenAI and OpenAI-compatible APIs including MiMo."""

    def __init__(self, provider_name, api_key, api_base_url, default_model, **kwargs):
        super().__init__(provider_name, api_key, api_base_url, default_model, **kwargs)
        self._client = OpenAI(api_key=api_key, base_url=api_base_url)
        self._async_client = AsyncOpenAI(api_key=api_key, base_url=api_base_url)

    def chat(self, messages, model=None, tools=None, temperature=0.7, max_tokens=4096, **kwargs):
        model_name = self.get_model_name(model)
        converted = self._convert_messages(messages)
        params = {
            "model": model_name,
            "messages": converted,
            "temperature": temperature,
            "max_completion_tokens": max_tokens,
        }
        # Prompt caching: add cache_control hint to system message for supported providers
        if converted and converted[0].get("role") == "system":
            converted[0]["cache_control"] = {"type": "ephemeral"}
        if tools and self.supports_tools:
            params["tools"] = tools
            params["tool_choice"] = kwargs.get("tool_choice", "auto")

        try:
            response = self._client.chat.completions.create(**params)
            choice = response.choices[0]
            tool_calls = []
            if choice.message.tool_calls:
                for tc in choice.message.tool_calls:
                    tool_calls.append({
                        "id": tc.id,
                        "type": "function",
                        "function": {
                            "name": tc.function.name,
                            "arguments": _parse_args(tc.function.arguments),
                        },
                    })
            usage = {}
            if response.usage:
                usage = {
                    "prompt_tokens": response.usage.prompt_tokens,
                    "completion_tokens": response.usage.completion_tokens,
                    "total_tokens": response.usage.total_tokens,
                }
            return ModelResponse(
                content=choice.message.content or "",
                tool_calls=tool_calls,
                finish_reason=choice.finish_reason or "stop",
                usage=usage,
                model=response.model,
                provider=self.provider_name,
            )
        except Exception as e:
            logger.error(f"Chat error ({self.provider_name}): {e}")
            raise

    async def chat_stream(self, messages, model=None, tools=None, temperature=0.7, max_tokens=4096, **kwargs):
        model_name = self.get_model_name(model)
        converted = self._convert_messages(messages)
        params = {
            "model": model_name,
            "messages": converted,
            "temperature": temperature,
            "max_completion_tokens": max_tokens,
            "stream": True,
        }
        # Prompt caching hint
        if converted and converted[0].get("role") == "system":
            converted[0]["cache_control"] = {"type": "ephemeral"}
        if tools and self.supports_tools:
            params["tools"] = tools
            params["tool_choice"] = kwargs.get("tool_choice", "auto")

        try:
            stream = await self._async_client.chat.completions.create(**params)
            tc_buf: dict[int, dict] = {}

            async for chunk in stream:
                if not chunk.choices:
                    if chunk.usage:
                        yield StreamChunk(usage={
                            "prompt_tokens": chunk.usage.prompt_tokens,
                            "completion_tokens": chunk.usage.completion_tokens,
                            "total_tokens": chunk.usage.total_tokens,
                        })
                    continue

                choice = chunk.choices[0]
                delta = choice.delta

                if delta.content:
                    yield StreamChunk(delta_content=delta.content)

                if delta.tool_calls:
                    for tc_delta in delta.tool_calls:
                        idx = tc_delta.index
                        if idx not in tc_buf:
                            tc_buf[idx] = {
                                "id": tc_delta.id or "",
                                "type": "function",
                                "function": {"name": "", "arguments": ""},
                            }
                        buf = tc_buf[idx]
                        if tc_delta.id:
                            buf["id"] = tc_delta.id
                        if tc_delta.function:
                            if tc_delta.function.name:
                                buf["function"]["name"] = tc_delta.function.name
                            if tc_delta.function.arguments is not None:
                                # MiMo may send dict or string - normalize to string first
                                arg_piece = _ensure_json_string(tc_delta.function.arguments)
                                buf["function"]["arguments"] += arg_piece

                if choice.finish_reason:
                    for idx in sorted(tc_buf.keys()):
                        tc = tc_buf[idx]
                        tc["function"]["arguments"] = _parse_args(tc["function"]["arguments"])
                        yield StreamChunk(delta_tool_call=tc)
                    yield StreamChunk(finish_reason=choice.finish_reason)

        except Exception as e:
            logger.error(f"Stream error ({self.provider_name}): {e}")
            raise

    def _convert_messages(self, messages: list[ModelMessage]) -> list[dict]:
        """Convert messages with full MiMo multimodal + tool support."""
        converted = []
        for msg in messages:
            d = {"role": msg.role}

            # Handle tool calls in assistant messages
            if msg.tool_calls:
                tc_list = []
                for tc in msg.tool_calls:
                    func = tc.get("function", {})
                    args = func.get("arguments", {})
                    # Ensure arguments is a JSON string for the API
                    if isinstance(args, dict):
                        args_str = json.dumps(args, ensure_ascii=False)
                    else:
                        args_str = str(args)
                    tc_list.append({
                        "id": tc.get("id", ""),
                        "type": "function",
                        "function": {
                            "name": func.get("name", ""),
                            "arguments": args_str,
                        },
                    })
                d["tool_calls"] = tc_list

            # Handle tool result messages
            if msg.role == "tool":
                d["content"] = msg.content or ""
                if msg.tool_call_id:
                    d["tool_call_id"] = msg.tool_call_id
                converted.append(d)
                continue

            # Handle multimodal user messages
            has_mm = bool(msg.images or msg.videos or msg.audios)
            if has_mm and msg.role == "user":
                content = []
                if msg.content:
                    content.append({"type": "text", "text": msg.content})
                if msg.images:
                    for img in msg.images:
                        url = img if img.startswith(("http", "data:")) else f"data:image/jpeg;base64,{img}"
                        content.append({"type": "image_url", "image_url": {"url": url}})
                if msg.videos:
                    for vid in msg.videos:
                        if isinstance(vid, dict):
                            content.append({"type": "video_url", "video_url": {"url": vid.get("url", "")}, "fps": vid.get("fps", 2), "media_resolution": vid.get("media_resolution", "default")})
                        else:
                            content.append({"type": "video_url", "video_url": {"url": str(vid)}, "fps": 2, "media_resolution": "default"})
                if msg.audios:
                    for aud in msg.audios:
                        if isinstance(aud, dict):
                            content.append({"type": "input_audio", "input_audio": {"data": aud.get("data", aud.get("url", ""))}})
                        else:
                            content.append({"type": "input_audio", "input_audio": {"data": str(aud)}})
                d["content"] = content
            else:
                d["content"] = msg.content or ""

            if msg.name:
                d["name"] = msg.name

            converted.append(d)
        return converted


class AnthropicAdapter(BaseModelAdapter):
    """Adapter for Anthropic Claude API."""

    def __init__(self, provider_name, api_key, api_base_url, default_model, **kwargs):
        super().__init__(provider_name, api_key, api_base_url, default_model, **kwargs)
        try:
            from anthropic import Anthropic, AsyncAnthropic
            self._client = Anthropic(api_key=api_key)
            self._async_client = AsyncAnthropic(api_key=api_key)
        except ImportError:
            raise ImportError("anthropic package required")

    def chat(self, messages, model=None, tools=None, temperature=0.7, max_tokens=4096, **kwargs):
        model_name = self.get_model_name(model)
        system_msg = ""
        chat_msgs = []
        for msg in messages:
            if msg.role == "system":
                system_msg = msg.content or ""
            else:
                chat_msgs.append(self._cv(msg))
        params = {"model": model_name, "messages": chat_msgs, "max_tokens": max_tokens, "temperature": temperature}
        if system_msg:
            params["system"] = system_msg
        if tools and self.supports_tools:
            params["tools"] = [{"name": t.get("function", t).get("name", ""), "description": t.get("function", t).get("description", ""), "input_schema": t.get("function", t).get("parameters", {})} for t in tools]
        resp = self._client.messages.create(**params)
        content = ""
        tool_calls = []
        for block in resp.content:
            if block.type == "text":
                content += block.text
            elif block.type == "tool_use":
                tool_calls.append({"id": block.id, "type": "function", "function": {"name": block.name, "arguments": block.input}})
        return ModelResponse(content=content, tool_calls=tool_calls, finish_reason=resp.stop_reason or "stop", usage={"prompt_tokens": resp.usage.input_tokens, "completion_tokens": resp.usage.output_tokens, "total_tokens": resp.usage.input_tokens + resp.usage.output_tokens}, model=resp.model, provider=self.provider_name)

    async def chat_stream(self, messages, model=None, tools=None, temperature=0.7, max_tokens=4096, **kwargs):
        model_name = self.get_model_name(model)
        system_msg = ""
        chat_msgs = []
        for msg in messages:
            if msg.role == "system":
                system_msg = msg.content or ""
            else:
                chat_msgs.append(self._cv(msg))
        params = {"model": model_name, "messages": chat_msgs, "max_tokens": max_tokens, "temperature": temperature}
        if system_msg:
            params["system"] = system_msg
        if tools and self.supports_tools:
            params["tools"] = [{"name": t.get("function", t).get("name", ""), "description": t.get("function", t).get("description", ""), "input_schema": t.get("function", t).get("parameters", {})} for t in tools]
        async with self._async_client.messages.stream(**params) as stream:
            cur_tool = None
            tool_json = ""
            async for event in stream:
                if event.type == "content_block_start":
                    if event.content_block.type == "tool_use":
                        cur_tool = {"id": event.content_block.id, "type": "function", "function": {"name": event.content_block.name, "arguments": ""}}
                        tool_json = ""
                elif event.type == "content_block_delta":
                    if event.delta.type == "text_delta":
                        yield StreamChunk(delta_content=event.delta.text)
                    elif event.delta.type == "input_json_delta":
                        tool_json += event.delta.partial_json
                elif event.type == "content_block_stop":
                    if cur_tool:
                        cur_tool["function"]["arguments"] = _parse_args(tool_json)
                        yield StreamChunk(delta_tool_call=cur_tool)
                        cur_tool = None
                elif event.type == "message_stop":
                    yield StreamChunk(finish_reason="stop")

    def _cv(self, msg):
        d = {"role": msg.role}
        if msg.images and self.supports_vision:
            content = []
            for img in msg.images:
                content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": img}})
            if msg.content:
                content.append({"type": "text", "text": msg.content})
            d["content"] = content
        elif msg.role == "tool":
            d["content"] = [{"type": "tool_result", "tool_use_id": msg.tool_call_id, "content": msg.content}]
        else:
            d["content"] = msg.content or ""
        return d
