"""
Utility Tools - A collection of lightweight, always-useful tools.
HTTP requests, JSON/YAML processing, regex, datetime, math, CSV, diff, hash, etc.
"""
import re
import json
import math
import hashlib
import base64
import uuid
import csv
import io
import subprocess
import sys
import platform
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any

from core.plugin_system import PluginBase, PluginMeta
from core.sandbox import validate_url, SandboxViolation


# ============================================================
#  HTTP Client — make API requests from within the agent
# ============================================================
class HttpPlugin(PluginBase):
    @classmethod
    def meta(cls) -> PluginMeta:
        return PluginMeta(
            name="http_request",
            description="Make HTTP requests (GET/POST/PUT/DELETE) to APIs and URLs",
            plugin_type="tool", category="web",
            tags=["http", "api", "request", "fetch", "rest"],
        )

    @classmethod
    def schema(cls) -> dict:
        return {
            "type": "function",
            "function": {
                "name": "http_request",
                "description": "Make an HTTP request. Use this to call REST APIs, download files, or interact with web services.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "url": {"type": "string", "description": "The URL to request"},
                        "method": {"type": "string", "enum": ["GET", "POST", "PUT", "DELETE", "PATCH"], "default": "GET"},
                        "headers": {"type": "object", "description": "Request headers as key-value pairs"},
                        "body": {"type": "string", "description": "Request body (for POST/PUT/PATCH). JSON string or form data."},
                        "timeout": {"type": "integer", "description": "Timeout in seconds (default: 15)", "default": 15},
                    },
                    "required": ["url"],
                },
            },
        }

    def execute(self, **kwargs) -> dict:
        import httpx
        url = kwargs.get("url", "")
        method = kwargs.get("method", "GET").upper()
        headers = kwargs.get("headers", {})
        body = kwargs.get("body", "")
        timeout = kwargs.get("timeout", 15)

        if not url:
            return {"success": False, "error": "No URL provided"}
        if not url.startswith(("http://", "https://")):
            url = "https://" + url

        # Block internal/private network access
        if not validate_url(url):
            return {"success": False, "error": f"安全限制: 禁止访问内部网络地址 {url}"}

        try:
            with httpx.Client(timeout=timeout, follow_redirects=True) as client:
                if method == "GET":
                    resp = client.get(url, headers=headers)
                elif method in ("POST", "PUT", "PATCH"):
                    # Try JSON first, fall back to raw body
                    try:
                        data = json.loads(body) if body else None
                        resp = client.request(method, url, headers=headers, json=data)
                    except (json.JSONDecodeError, TypeError):
                        resp = client.request(method, url, headers=headers, content=body)
                elif method == "DELETE":
                    resp = client.delete(url, headers=headers)
                else:
                    return {"success": False, "error": f"Unsupported method: {method}"}

            content_type = resp.headers.get("content-type", "")
            if "json" in content_type:
                try:
                    return {"success": True, "status": resp.status_code, "headers": dict(resp.headers), "json": resp.json(), "url": str(resp.url)}
                except Exception:
                    pass

            return {
                "success": True, "status": resp.status_code,
                "content": resp.text[:5000],
                "content_type": content_type,
                "url": str(resp.url),
            }
        except httpx.TimeoutException:
            return {"success": False, "error": f"Timeout after {timeout}s"}
        except Exception as e:
            return {"success": False, "error": str(e)}


# ============================================================
#  JSON Processor — parse, query, transform JSON data
# ============================================================
class JsonToolPlugin(PluginBase):
    @classmethod
    def meta(cls) -> PluginMeta:
        return PluginMeta(
            name="json_tool",
            description="Parse, query, and transform JSON data",
            plugin_type="tool", category="data",
            tags=["json", "parse", "query", "transform", "data"],
        )

    @classmethod
    def schema(cls) -> dict:
        return {
            "type": "function",
            "function": {
                "name": "json_tool",
                "description": "Parse JSON, extract values by path, or transform JSON structure. Use dot notation for nested access (e.g. 'user.name').",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["parse", "query", "pretty", "merge", "keys"], "description": "Action to perform"},
                        "data": {"type": "string", "description": "JSON string to process"},
                        "path": {"type": "string", "description": "Dot-notation path for query (e.g. 'users.0.name')"},
                        "merge_with": {"type": "string", "description": "JSON string to merge with (for merge action)"},
                    },
                    "required": ["action", "data"],
                },
            },
        }

    def execute(self, **kwargs) -> dict:
        action = kwargs.get("action", "parse")
        data_str = kwargs.get("data", "")
        path = kwargs.get("path", "")
        merge_str = kwargs.get("merge_with", "")

        try:
            data = json.loads(data_str)
        except json.JSONDecodeError as e:
            return {"success": False, "error": f"Invalid JSON: {e}"}

        try:
            if action == "parse":
                return {"success": True, "data": data, "type": type(data).__name__}

            elif action == "query":
                if not path:
                    return {"success": False, "error": "Path required for query"}
                result = data
                for key in path.split("."):
                    if isinstance(result, list):
                        result = result[int(key)]
                    elif isinstance(result, dict):
                        result = result[key]
                    else:
                        return {"success": False, "error": f"Cannot traverse into {type(result).__name__}"}
                return {"success": True, "result": result, "type": type(result).__name__}

            elif action == "pretty":
                return {"success": True, "formatted": json.dumps(data, ensure_ascii=False, indent=2)}

            elif action == "merge":
                other = json.loads(merge_str)
                if isinstance(data, dict) and isinstance(other, dict):
                    data.update(other)
                    return {"success": True, "merged": data}
                return {"success": False, "error": "Both data must be objects for merge"}

            elif action == "keys":
                if isinstance(data, dict):
                    return {"success": True, "keys": list(data.keys())}
                elif isinstance(data, list):
                    return {"success": True, "length": len(data), "indices": list(range(len(data)))}
                return {"success": False, "error": "Data must be object or array for keys"}

            return {"success": False, "error": f"Unknown action: {action}"}
        except Exception as e:
            return {"success": False, "error": str(e)}


# ============================================================
#  Regex Tool — pattern matching and text extraction
# ============================================================
class RegexPlugin(PluginBase):
    @classmethod
    def meta(cls) -> PluginMeta:
        return PluginMeta(
            name="regex_tool",
            description="Search, match, extract, and replace text using regular expressions",
            plugin_type="tool", category="data",
            tags=["regex", "pattern", "search", "extract", "replace"],
        )

    @classmethod
    def schema(cls) -> dict:
        return {
            "type": "function",
            "function": {
                "name": "regex_tool",
                "description": "Search, extract, or replace text using regex patterns. Supports Python regex syntax.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["findall", "search", "match", "replace", "split"], "description": "Regex action"},
                        "text": {"type": "string", "description": "Input text to search in"},
                        "pattern": {"type": "string", "description": "Regex pattern"},
                        "replacement": {"type": "string", "description": "Replacement string (for replace action). Use \\1 for groups."},
                        "flags": {"type": "string", "description": "Flags: 'i' for case-insensitive, 'm' for multiline, 's' for dotall"},
                    },
                    "required": ["action", "text", "pattern"],
                },
            },
        }

    def execute(self, **kwargs) -> dict:
        action = kwargs.get("action", "findall")
        text = kwargs.get("text", "")
        pattern = kwargs.get("pattern", "")
        replacement = kwargs.get("replacement", "")
        flags_str = kwargs.get("flags", "")

        flags = 0
        if "i" in flags_str: flags |= re.IGNORECASE
        if "m" in flags_str: flags |= re.MULTILINE
        if "s" in flags_str: flags |= re.DOTALL

        try:
            if action == "findall":
                results = re.findall(pattern, text, flags)
                return {"success": True, "matches": results[:100], "count": len(results)}

            elif action == "search":
                m = re.search(pattern, text, flags)
                if m:
                    return {"success": True, "found": True, "match": m.group(), "groups": list(m.groups()), "span": m.span()}
                return {"success": True, "found": False}

            elif action == "match":
                m = re.match(pattern, text, flags)
                if m:
                    return {"success": True, "found": True, "match": m.group(), "groups": list(m.groups())}
                return {"success": True, "found": False}

            elif action == "replace":
                result = re.sub(pattern, replacement, text, flags=flags)
                return {"success": True, "result": result, "changed": result != text}

            elif action == "split":
                parts = re.split(pattern, text, flags=flags)
                return {"success": True, "parts": parts[:100], "count": len(parts)}

            return {"success": False, "error": f"Unknown action: {action}"}
        except re.error as e:
            return {"success": False, "error": f"Invalid regex: {e}"}
        except Exception as e:
            return {"success": False, "error": str(e)}


# ============================================================
#  DateTime Tool — timezone-aware datetime operations
# ============================================================
class DateTimePlugin(PluginBase):
    @classmethod
    def meta(cls) -> PluginMeta:
        return PluginMeta(
            name="datetime_tool",
            description="Get current time, convert timestamps, calculate time differences, format dates",
            plugin_type="tool", category="utility",
            tags=["time", "date", "datetime", "timestamp", "timezone"],
        )

    @classmethod
    def schema(cls) -> dict:
        return {
            "type": "function",
            "function": {
                "name": "datetime_tool",
                "description": "Get current datetime, convert timestamps, calculate durations, format dates. Default timezone is Asia/Shanghai (UTC+8).",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["now", "convert", "diff", "format", "parse"], "description": "Action to perform"},
                        "timestamp": {"type": "number", "description": "Unix timestamp (seconds) for convert"},
                        "date_string": {"type": "string", "description": "Date string for parse (e.g. '2024-01-15 10:30:00')"},
                        "format": {"type": "string", "description": "strftime format string (e.g. '%Y-%m-%d %H:%M')"},
                        "timezone_offset": {"type": "integer", "description": "UTC offset in hours (default: 8 for China)", "default": 8},
                    },
                    "required": ["action"],
                },
            },
        }

    def execute(self, **kwargs) -> dict:
        action = kwargs.get("action", "now")
        ts = kwargs.get("timestamp")
        date_str = kwargs.get("date_string", "")
        fmt = kwargs.get("format", "%Y-%m-%d %H:%M:%S")
        tz_offset = kwargs.get("timezone_offset", 8)
        tz = timezone(timedelta(hours=tz_offset))

        try:
            if action == "now":
                now = datetime.now(tz)
                return {"success": True, "datetime": now.strftime(fmt), "timestamp": int(now.timestamp()), "iso": now.isoformat(), "timezone": f"UTC+{tz_offset}"}

            elif action == "convert":
                if ts is None:
                    return {"success": False, "error": "timestamp required"}
                dt = datetime.fromtimestamp(ts, tz=tz)
                return {"success": True, "datetime": dt.strftime(fmt), "iso": dt.isoformat(), "weekday": dt.strftime("%A")}

            elif action == "diff":
                if not date_str:
                    return {"success": False, "error": "date_string required for diff"}
                dt = datetime.strptime(date_str, fmt).replace(tzinfo=tz)
                now = datetime.now(tz)
                delta = now - dt
                return {"success": True, "diff_seconds": int(delta.total_seconds()), "diff_days": delta.days, "diff_hours": delta.total_seconds() / 3600}

            elif action == "format":
                if not date_str:
                    return {"success": False, "error": "date_string required"}
                dt = datetime.fromisoformat(date_str)
                return {"success": True, "formatted": dt.strftime(fmt)}

            elif action == "parse":
                if not date_str:
                    return {"success": False, "error": "date_string required"}
                dt = datetime.strptime(date_str, fmt).replace(tzinfo=tz)
                return {"success": True, "timestamp": int(dt.timestamp()), "iso": dt.isoformat(), "weekday": dt.strftime("%A")}

            return {"success": False, "error": f"Unknown action: {action}"}
        except Exception as e:
            return {"success": False, "error": str(e)}


# ============================================================
#  Calculator — safe math expression evaluation
# ============================================================
class CalculatorPlugin(PluginBase):
    @classmethod
    def meta(cls) -> PluginMeta:
        return PluginMeta(
            name="calculator",
            description="Evaluate mathematical expressions safely. Supports arithmetic, trig, log, stats.",
            plugin_type="tool", category="utility",
            tags=["math", "calculate", "arithmetic", "statistics"],
        )

    @classmethod
    def schema(cls) -> dict:
        return {
            "type": "function",
            "function": {
                "name": "calculator",
                "description": "Evaluate a math expression. Supports: +, -, *, /, //, %, **, sqrt, sin, cos, tan, log, log10, abs, round, pi, e. Examples: '2**10', 'sqrt(144)', 'sin(pi/2)', 'log(100)'",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "expression": {"type": "string", "description": "Math expression to evaluate"},
                    },
                    "required": ["expression"],
                },
            },
        }

    def execute(self, **kwargs) -> dict:
        expr = kwargs.get("expression", "")
        if not expr:
            return {"success": False, "error": "No expression provided"}

        # Safe namespace: only math functions
        safe_ns = {
            "__builtins__": {},
            "abs": abs, "round": round, "min": min, "max": max,
            "sum": sum, "len": len, "int": int, "float": float,
            "sqrt": math.sqrt, "sin": math.sin, "cos": math.cos, "tan": math.tan,
            "asin": math.asin, "acos": math.acos, "atan": math.atan,
            "log": math.log, "log2": math.log2, "log10": math.log10,
            "exp": math.exp, "pow": math.pow,
            "ceil": math.ceil, "floor": math.floor,
            "pi": math.pi, "e": math.e, "tau": math.tau,
            "factorial": math.factorial, "gcd": math.gcd,
            "radians": math.radians, "degrees": math.degrees,
            "hypot": math.hypot,
        }

        try:
            result = eval(expr, safe_ns)
            return {"success": True, "expression": expr, "result": result, "type": type(result).__name__}
        except Exception as e:
            return {"success": False, "error": str(e), "expression": expr}


# ============================================================
#  CSV Processor — read, analyze, convert CSV data
# ============================================================
class CsvPlugin(PluginBase):
    @classmethod
    def meta(cls) -> PluginMeta:
        return PluginMeta(
            name="csv_tool",
            description="Read, parse, and analyze CSV data",
            plugin_type="tool", category="data",
            tags=["csv", "data", "table", "spreadsheet", "analysis"],
        )

    @classmethod
    def schema(cls) -> dict:
        return {
            "type": "function",
            "function": {
                "name": "csv_tool",
                "description": "Parse CSV text and analyze it. Returns headers, row count, sample rows, and statistics.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["parse", "head", "describe", "to_json", "filter"], "description": "Action to perform"},
                        "csv_text": {"type": "string", "description": "Raw CSV text content"},
                        "delimiter": {"type": "string", "description": "Field delimiter (default: auto-detect)", "default": ","},
                        "max_rows": {"type": "integer", "description": "Max rows to return (default: 50)", "default": 50},
                        "column": {"type": "string", "description": "Column name for filter/describe"},
                        "filter_value": {"type": "string", "description": "Value to filter by (for filter action)"},
                    },
                    "required": ["action", "csv_text"],
                },
            },
        }

    def execute(self, **kwargs) -> dict:
        action = kwargs.get("action", "parse")
        csv_text = kwargs.get("csv_text", "")
        delimiter = kwargs.get("delimiter", ",")
        max_rows = kwargs.get("max_rows", 50)
        column = kwargs.get("column", "")
        filter_val = kwargs.get("filter_value", "")

        if not csv_text:
            return {"success": False, "error": "No CSV data provided"}

        try:
            # Auto-detect delimiter
            if delimiter == ",":
                sniffer = csv.Sniffer()
                try:
                    dialect = sniffer.sniff(csv_text[:1024])
                    delimiter = dialect.delimiter
                except csv.Error:
                    pass

            reader = csv.DictReader(io.StringIO(csv_text), delimiter=delimiter)
            rows = list(reader)

            if not rows:
                return {"success": False, "error": "No data rows found"}

            headers = list(rows[0].keys())

            if action == "parse":
                return {"success": True, "headers": headers, "total_rows": len(rows), "sample": rows[:max_rows], "delimiter": delimiter}

            elif action == "head":
                return {"success": True, "headers": headers, "rows": rows[:max_rows]}

            elif action == "describe":
                if column:
                    values = [r.get(column, "") for r in rows]
                    nums = []
                    for v in values:
                        try: nums.append(float(v))
                        except: pass
                    if nums:
                        return {"success": True, "column": column, "count": len(nums), "min": min(nums), "max": max(nums), "mean": sum(nums)/len(nums), "sum": sum(nums)}
                    return {"success": True, "column": column, "unique": len(set(values)), "sample": list(set(values))[:20]}
                # Describe all columns
                desc = {}
                for h in headers:
                    values = [r.get(h, "") for r in rows]
                    nums = []
                    for v in values:
                        try: nums.append(float(v))
                        except: pass
                    if nums:
                        desc[h] = {"type": "numeric", "min": min(nums), "max": max(nums), "mean": round(sum(nums)/len(nums), 2)}
                    else:
                        desc[h] = {"type": "text", "unique": len(set(values))}
                return {"success": True, "columns": desc, "total_rows": len(rows)}

            elif action == "to_json":
                return {"success": True, "json": json.dumps(rows[:max_rows], ensure_ascii=False, indent=2)}

            elif action == "filter":
                if not column or filter_val is None:
                    return {"success": False, "error": "column and filter_value required"}
                filtered = [r for r in rows if filter_val.lower() in str(r.get(column, "")).lower()]
                return {"success": True, "filtered_rows": filtered[:max_rows], "total_matches": len(filtered)}

            return {"success": False, "error": f"Unknown action: {action}"}
        except Exception as e:
            return {"success": False, "error": str(e)}


# ============================================================
#  Hash Tool — compute hashes for strings and files
# ============================================================
class HashPlugin(PluginBase):
    @classmethod
    def meta(cls) -> PluginMeta:
        return PluginMeta(
            name="hash_tool",
            description="Compute MD5, SHA1, SHA256 hashes for strings and files",
            plugin_type="tool", category="utility",
            tags=["hash", "md5", "sha", "checksum", "crypto"],
        )

    @classmethod
    def schema(cls) -> dict:
        return {
            "type": "function",
            "function": {
                "name": "hash_tool",
                "description": "Compute hash of a string or file. Supports MD5, SHA1, SHA256, SHA512.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string", "description": "Text to hash"},
                        "algorithm": {"type": "string", "enum": ["md5", "sha1", "sha256", "sha512"], "default": "sha256"},
                    },
                    "required": ["text"],
                },
            },
        }

    def execute(self, **kwargs) -> dict:
        text = kwargs.get("text", "")
        algo = kwargs.get("algorithm", "sha256")

        if not text:
            return {"success": False, "error": "No text provided"}

        try:
            h = hashlib.new(algo)
            h.update(text.encode("utf-8"))
            return {"success": True, "algorithm": algo, "hash": h.hexdigest(), "text_length": len(text)}
        except ValueError:
            return {"success": False, "error": f"Unknown algorithm: {algo}"}
        except Exception as e:
            return {"success": False, "error": str(e)}


# ============================================================
#  Base64 Tool — encode/decode base64
# ============================================================
class Base64Plugin(PluginBase):
    @classmethod
    def meta(cls) -> PluginMeta:
        return PluginMeta(
            name="base64_tool",
            description="Encode and decode base64 strings",
            plugin_type="tool", category="utility",
            tags=["base64", "encode", "decode", "convert"],
        )

    @classmethod
    def schema(cls) -> dict:
        return {
            "type": "function",
            "function": {
                "name": "base64_tool",
                "description": "Encode text to base64 or decode base64 to text.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["encode", "decode"], "description": "encode or decode"},
                        "text": {"type": "string", "description": "Text to encode or base64 string to decode"},
                    },
                    "required": ["action", "text"],
                },
            },
        }

    def execute(self, **kwargs) -> dict:
        action = kwargs.get("action", "encode")
        text = kwargs.get("text", "")

        if not text:
            return {"success": False, "error": "No text provided"}

        try:
            if action == "encode":
                encoded = base64.b64encode(text.encode("utf-8")).decode("ascii")
                return {"success": True, "encoded": encoded, "length": len(encoded)}
            elif action == "decode":
                decoded = base64.b64decode(text).decode("utf-8")
                return {"success": True, "decoded": decoded, "length": len(decoded)}
            return {"success": False, "error": f"Unknown action: {action}"}
        except Exception as e:
            return {"success": False, "error": str(e)}


# ============================================================
#  UUID Tool — generate UUIDs
# ============================================================
class UuidPlugin(PluginBase):
    @classmethod
    def meta(cls) -> PluginMeta:
        return PluginMeta(
            name="uuid_tool",
            description="Generate UUIDs (v1, v4) and short IDs",
            plugin_type="tool", category="utility",
            tags=["uuid", "id", "generate", "unique"],
        )

    @classmethod
    def schema(cls) -> dict:
        return {
            "type": "function",
            "function": {
                "name": "uuid_tool",
                "description": "Generate UUID v4 (random) or short unique IDs.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "type": {"type": "string", "enum": ["uuid4", "short", "timestamp"], "default": "uuid4"},
                        "count": {"type": "integer", "description": "Number of IDs to generate (default: 1)", "default": 1},
                    },
                },
            },
        }

    def execute(self, **kwargs) -> dict:
        id_type = kwargs.get("type", "uuid4")
        count = min(kwargs.get("count", 1), 50)

        try:
            ids = []
            for _ in range(count):
                if id_type == "uuid4":
                    ids.append(str(uuid.uuid4()))
                elif id_type == "short":
                    ids.append(uuid.uuid4().hex[:12])
                elif id_type == "timestamp":
                    import time
                    ids.append(f"{int(time.time())}-{uuid.uuid4().hex[:8]}")
            return {"success": True, "type": id_type, "ids": ids, "count": len(ids)}
        except Exception as e:
            return {"success": False, "error": str(e)}


# ============================================================
#  Diff Tool — compare two texts
# ============================================================
class DiffPlugin(PluginBase):
    @classmethod
    def meta(cls) -> PluginMeta:
        return PluginMeta(
            name="diff_tool",
            description="Compare two texts and show differences",
            plugin_type="tool", category="utility",
            tags=["diff", "compare", "text", "changes"],
        )

    @classmethod
    def schema(cls) -> dict:
        return {
            "type": "function",
            "function": {
                "name": "diff_tool",
                "description": "Compare two texts line by line and show additions, deletions, and changes.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "text_a": {"type": "string", "description": "Original text"},
                        "text_b": {"type": "string", "description": "Modified text"},
                        "context_lines": {"type": "integer", "description": "Number of context lines around changes (default: 2)", "default": 2},
                    },
                    "required": ["text_a", "text_b"],
                },
            },
        }

    def execute(self, **kwargs) -> dict:
        import difflib
        text_a = kwargs.get("text_a", "")
        text_b = kwargs.get("text_b", "")
        context = kwargs.get("context_lines", 2)

        lines_a = text_a.splitlines(keepends=True)
        lines_b = text_b.splitlines(keepends=True)

        diff = list(difflib.unified_diff(lines_a, lines_b, fromfile="a", tofile="b", n=context))
        added = sum(1 for l in diff if l.startswith("+") and not l.startswith("+++"))
        removed = sum(1 for l in diff if l.startswith("-") and not l.startswith("---"))

        return {
            "success": True,
            "diff": "".join(diff)[:5000],
            "lines_added": added,
            "lines_removed": removed,
            "is_identical": added == 0 and removed == 0,
        }


# ============================================================
#  System Info — environment and system details
# ============================================================
class SystemInfoPlugin(PluginBase):
    @classmethod
    def meta(cls) -> PluginMeta:
        return PluginMeta(
            name="system_info",
            description="Get system information: OS, Python version, disk, memory, CPU",
            plugin_type="tool", category="system",
            tags=["system", "info", "environment", "platform"],
        )

    @classmethod
    def schema(cls) -> dict:
        return {
            "type": "function",
            "function": {
                "name": "system_info",
                "description": "Get system information including OS, Python version, disk space, and current directory.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "detail": {"type": "string", "enum": ["basic", "full", "disk", "env"], "default": "basic"},
                    },
                },
            },
        }

    def execute(self, **kwargs) -> dict:
        detail = kwargs.get("detail", "basic")

        info = {
            "os": platform.system(),
            "os_version": platform.version(),
            "platform": platform.platform(),
            "python": platform.python_version(),
            "cwd": str(Path.cwd()),
            "hostname": platform.node(),
        }

        if detail in ("full", "disk"):
            import shutil
            total, used, free = shutil.disk_usage(Path.cwd())
            info["disk"] = {
                "total_gb": round(total / (1024**3), 1),
                "used_gb": round(used / (1024**3), 1),
                "free_gb": round(free / (1024**3), 1),
                "percent_used": round(used / total * 100, 1),
            }

        if detail == "env":
            info["env_vars"] = {k: v for k, v in os.environ.items() if not k.startswith("_") and "key" not in k.lower() and "secret" not in k.lower() and "password" not in k.lower()}

        if detail == "full":
            info["cpu_count"] = os.cpu_count()
            info["machine"] = platform.machine()
            info["processor"] = platform.processor()

        return {"success": True, **info}
