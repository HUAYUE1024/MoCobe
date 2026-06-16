"""
Tool Enhancer - Adds tool calling capability to models that don't support it natively.
Converts tool schemas into prompt instructions and parses tool calls from model output.
This is the key adapter that makes ANY model tool-capable.
"""
import json
import re
import logging
from typing import Any

from .base_adapter import ModelMessage, ModelResponse

logger = logging.getLogger(__name__)

# System prompt template for tool-augmented models
TOOL_SYSTEM_PROMPT = """You have access to the following tools. To use a tool, respond with a JSON block in this exact format:

<tool_call>
{"name": "tool_name", "arguments": {"arg1": "value1", "arg2": "value2"}}
</tool_call>

You can call multiple tools by including multiple <tool_call> blocks.
After calling tools, wait for the results before continuing.

Available tools:
{tool_descriptions}

Important rules:
- Always use the exact tool names as specified above
- Arguments must be valid JSON
- Only call tools when necessary to answer the user's question
- If you can answer without tools, respond normally"""

TOOL_RESULT_PROMPT = """Tool result for {tool_name}:
```json
{result}
```

Based on this result, continue your response or call more tools if needed."""


class ToolEnhancer:
    """
    Enhances models without native tool support by:
    1. Converting tool schemas to prompt instructions
    2. Parsing tool call patterns from model output
    3. Injecting tool results back into the conversation
    """

    @staticmethod
    def inject_tool_prompt(messages: list[ModelMessage], tools: list[dict]) -> list[ModelMessage]:
        """Inject tool descriptions into the system message."""
        if not tools:
            return messages

        tool_descriptions = []
        for tool in tools:
            func = tool.get("function", tool)
            name = func.get("name", "unknown")
            desc = func.get("description", "No description")
            params = func.get("parameters", {})
            param_props = params.get("properties", {})
            required = params.get("required", [])

            param_str = ""
            for pname, pinfo in param_props.items():
                req = " (required)" if pname in required else " (optional)"
                ptype = pinfo.get("type", "string")
                pdesc = pinfo.get("description", "")
                enum_vals = pinfo.get("enum")
                enum_str = f" [choices: {', '.join(enum_vals)}]" if enum_vals else ""
                param_str += f"    - {pname} ({ptype}){req}: {pdesc}{enum_str}\n"

            tool_descriptions.append(f"- **{name}**: {desc}\n  Parameters:\n{param_str}")

        tool_prompt = TOOL_SYSTEM_PROMPT.format(tool_descriptions="\n".join(tool_descriptions))

        # Inject into system message or create one
        enhanced = []
        injected = False
        for msg in messages:
            if msg.role == "system" and not injected:
                enhanced.append(ModelMessage(
                    role="system",
                    content=msg.content + "\n\n" + tool_prompt if msg.content else tool_prompt,
                ))
                injected = True
            else:
                enhanced.append(msg)

        if not injected:
            enhanced.insert(0, ModelMessage(role="system", content=tool_prompt))

        return enhanced

    @staticmethod
    def parse_tool_calls(content: str) -> list[dict]:
        """Parse tool call patterns from model output."""
        tool_calls = []

        # Pattern: <tool_call>...</tool_call>
        pattern = r'<tool_call>\s*(\{.*?\})\s*</tool_call>'
        matches = re.findall(pattern, content, re.DOTALL)

        for i, match in enumerate(matches):
            try:
                data = json.loads(match)
                name = data.get("name", "")
                arguments = data.get("arguments", {})
                if isinstance(arguments, str):
                    arguments = json.loads(arguments)
                tool_calls.append({
                    "id": f"call_{i}_{name}",
                    "type": "function",
                    "function": {
                        "name": name,
                        "arguments": arguments,
                    },
                })
            except (json.JSONDecodeError, KeyError) as e:
                logger.warning(f"Failed to parse tool call: {e}, raw: {match}")

        # Also try to parse ```json {...}``` blocks that look like tool calls
        if not tool_calls:
            json_pattern = r'```(?:json)?\s*(\{[^`]*?"name"\s*:\s*"[^"]+?"[^`]*?\})\s*```'
            json_matches = re.findall(json_pattern, content, re.DOTALL)
            for match in json_matches:
                try:
                    data = json.loads(match)
                    if "name" in data and ("arguments" in data or "parameters" in data):
                        arguments = data.get("arguments", data.get("parameters", {}))
                        tool_calls.append({
                            "id": f"call_{len(tool_calls)}_{data['name']}",
                            "type": "function",
                            "function": {
                                "name": data["name"],
                                "arguments": arguments,
                            },
                        })
                except json.JSONDecodeError:
                    pass

        return tool_calls

    @staticmethod
    def strip_tool_calls(content: str) -> str:
        """Remove tool call patterns from the content, leaving only the natural language response."""
        # Remove <tool_call>...</tool_call> blocks
        cleaned = re.sub(r'<tool_call>\s*\{.*?\}\s*</tool_call>', '', content, flags=re.DOTALL)
        # Remove ```json blocks that contain tool calls
        cleaned = re.sub(r'```(?:json)?\s*\{[^`]*?"name"\s*:\s*"[^"]+?"[^`]*?\}\s*```', '', cleaned, flags=re.DOTALL)
        return cleaned.strip()

    @staticmethod
    def format_tool_result(tool_name: str, result: Any) -> str:
        """Format a tool result for injection back into the conversation."""
        if isinstance(result, dict):
            result_str = json.dumps(result, ensure_ascii=False, indent=2)
        else:
            result_str = str(result)

        return TOOL_RESULT_PROMPT.format(tool_name=tool_name, result=result_str)

    @staticmethod
    def enhance_response(response: ModelResponse) -> ModelResponse:
        """
        Enhance a response from a non-tool-capable model:
        - Parse tool calls from the content
        - Strip tool call patterns from the display content
        """
        if response.tool_calls:
            return response  # Already has native tool calls

        tool_calls = ToolEnhancer.parse_tool_calls(response.content)
        if tool_calls:
            response.tool_calls = tool_calls
            response.content = ToolEnhancer.strip_tool_calls(response.content)

        return response


class MultimodalEnhancer:
    """
    Enhances models without native vision support by extracting image information.
    """

    @staticmethod
    def enhance_messages_for_text_only(messages: list[ModelMessage]) -> list[ModelMessage]:
        """Convert multimodal messages to text-only for non-vision models."""
        enhanced = []
        for msg in messages:
            if msg.images:
                # Extract any existing text content
                text_content = msg.content or ""
                # Add image metadata as text
                for i, img in enumerate(msg.images):
                    text_content += f"\n[Image {i+1}: User uploaded an image. Image data is base64 encoded, {len(img)} characters.]"
                enhanced.append(ModelMessage(
                    role=msg.role,
                    content=text_content,
                    name=msg.name,
                    tool_calls=msg.tool_calls,
                    tool_call_id=msg.tool_call_id,
                ))
            else:
                enhanced.append(msg)
        return enhanced


# Global instances
tool_enhancer = ToolEnhancer()
multimodal_enhancer = MultimodalEnhancer()
