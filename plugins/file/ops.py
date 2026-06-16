"""
File Operations Plugin - Safe file read/write with workspace sandbox.
All operations are restricted to the per-conversation workspace.
"""
import os
import json
import shutil
import mimetypes
from pathlib import Path
from typing import Any

from core.plugin_system import PluginBase, PluginMeta
from core.sandbox import validate_path, get_workspace, SandboxViolation


def _detect_file_type(file_path: str) -> dict:
    """Detect file type and return metadata."""
    path = Path(file_path)
    ext = path.suffix.lower()
    mime, _ = mimetypes.guess_type(file_path)

    # File type categories
    text_extensions = {
        ".txt", ".md", ".rst", ".log", ".ini", ".cfg", ".conf",
        ".py", ".js", ".ts", ".jsx", ".tsx", ".html", ".css", ".scss",
        ".json", ".yaml", ".yml", ".toml", ".xml", ".csv", ".tsv",
        ".sh", ".bash", ".zsh", ".fish", ".ps1", ".bat", ".cmd",
        ".sql", ".r", ".rb", ".go", ".rs", ".java", ".c", ".cpp", ".h",
        ".env", ".gitignore", ".dockerfile", ".makefile",
    }
    image_extensions = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".svg", ".ico"}
    data_extensions = {".json", ".csv", ".tsv", ".yaml", ".yml", ".toml", ".xml"}

    category = "unknown"
    if ext in text_extensions:
        category = "text"
    elif ext in image_extensions:
        category = "image"
    elif ext in data_extensions:
        category = "data"
    elif ext == ".pdf":
        category = "pdf"

    return {
        "extension": ext,
        "mime_type": mime,
        "category": category,
        "is_text": category in ("text", "data"),
        "is_image": category == "image",
    }


class FileReaderPlugin(PluginBase):
    """Read files with automatic format detection and encoding handling."""

    @classmethod
    def meta(cls) -> PluginMeta:
        return PluginMeta(
            name="file_reader",
            version="1.0.0",
            description="Read files with automatic format detection, supports text, code, images, data files",
            plugin_type="tool",
            category="file",
            tags=["file", "read", "text", "data", "image"],
        )

    @classmethod
    def schema(cls) -> dict:
        return {
            "type": "function",
            "function": {
                "name": "file_reader",
                "description": "Read a file and return its contents. Auto-detects format (text, code, JSON, CSV, YAML, images). For text files returns content string, for images returns base64 data.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "file_path": {
                            "type": "string",
                            "description": "Path to the file to read",
                        },
                        "encoding": {
                            "type": "string",
                            "description": "File encoding (default: auto-detect)",
                            "default": "auto",
                        },
                        "max_lines": {
                            "type": "integer",
                            "description": "Max lines to read for text files (default: all)",
                        },
                        "line_range": {
                            "type": "string",
                            "description": "Read specific line range, e.g. '10-50'",
                        },
                    },
                    "required": ["file_path"],
                },
            },
        }

    def execute(self, **kwargs) -> dict:
        file_path = kwargs.get("file_path", "")
        encoding = kwargs.get("encoding", "auto")
        max_lines = kwargs.get("max_lines")
        line_range = kwargs.get("line_range")

        # Resolve relative to workspace
        if not os.path.isabs(file_path):
            ws = get_workspace()
            if ws:
                candidate = ws / file_path
                if candidate.exists():
                    file_path = str(candidate)

        # Validate path is inside workspace
        try:
            abs_path = str(validate_path(file_path))
        except SandboxViolation as e:
            return {"success": False, "error": f"安全限制: {e}"}

        if not os.path.exists(abs_path):
            return {"success": False, "error": f"File not found: {file_path}"}
        file_info = _detect_file_type(abs_path)

        try:
            if file_info["is_image"]:
                return self._read_image(abs_path, file_info)
            else:
                return self._read_text(abs_path, file_info, encoding, max_lines, line_range)
        except Exception as e:
            return {"success": False, "error": str(e)}

    def _read_text(self, path: str, file_info: dict, encoding: str, max_lines: int, line_range: str) -> dict:
        # Detect encoding
        if encoding == "auto":
            encoding = self._detect_encoding(path)

        with open(path, "r", encoding=encoding, errors="replace") as f:
            lines = f.readlines()

        total_lines = len(lines)

        # Apply line range
        if line_range:
            try:
                parts = line_range.split("-")
                start = max(1, int(parts[0])) - 1
                end = min(total_lines, int(parts[1])) if len(parts) > 1 else total_lines
                lines = lines[start:end]
            except (ValueError, IndexError):
                pass
        elif max_lines:
            lines = lines[:max_lines]

        content = "".join(lines)

        # Try parsing structured data
        parsed = None
        if file_info["extension"] in (".json",):
            try:
                parsed = json.loads(content)
            except json.JSONDecodeError:
                pass
        elif file_info["extension"] in (".yaml", ".yml"):
            try:
                import yaml
                parsed = yaml.safe_load(content)
            except Exception:
                pass

        result = {
            "success": True,
            "content": content,
            "file_path": path,
            "file_name": os.path.basename(path),
            "file_type": file_info,
            "total_lines": total_lines,
            "lines_read": len(lines),
            "encoding": encoding,
            "size_bytes": os.path.getsize(path),
        }
        if parsed is not None:
            result["parsed"] = parsed

        return result

    def _read_image(self, path: str, file_info: dict) -> dict:
        import base64
        with open(path, "rb") as f:
            data = f.read()

        b64 = base64.b64encode(data).decode("utf-8")
        mime = file_info["mime_type"] or "image/png"

        return {
            "success": True,
            "type": "image",
            "data": b64,
            "mime_type": mime,
            "file_path": path,
            "file_name": os.path.basename(path),
            "size_bytes": len(data),
            "format": f"data:{mime};base64,{b64[:100]}...",
        }

    @staticmethod
    def _detect_encoding(path: str) -> str:
        try:
            import chardet
            with open(path, "rb") as f:
                raw = f.read(10000)
            result = chardet.detect(raw)
            return result.get("encoding", "utf-8") or "utf-8"
        except Exception:
            return "utf-8"


class FileWriterPlugin(PluginBase):
    """Write files with automatic directory creation and backup."""

    @classmethod
    def meta(cls) -> PluginMeta:
        return PluginMeta(
            name="file_writer",
            version="1.0.0",
            description="Write files with automatic directory creation, supports text and data formats",
            plugin_type="tool",
            category="file",
            tags=["file", "write", "create", "save"],
        )

    @classmethod
    def schema(cls) -> dict:
        return {
            "type": "function",
            "function": {
                "name": "file_writer",
                "description": "Write content to a file. Creates directories if needed. Supports text, JSON, YAML, CSV formats.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "file_path": {
                            "type": "string",
                            "description": "Path to write the file",
                        },
                        "content": {
                            "type": "string",
                            "description": "Content to write",
                        },
                        "mode": {
                            "type": "string",
                            "enum": ["write", "append"],
                            "description": "Write mode (default: write)",
                            "default": "write",
                        },
                        "encoding": {
                            "type": "string",
                            "description": "File encoding (default: utf-8)",
                            "default": "utf-8",
                        },
                    },
                    "required": ["file_path", "content"],
                },
            },
        }

    def execute(self, **kwargs) -> dict:
        file_path = kwargs.get("file_path", "")
        content = kwargs.get("content", "")
        mode = kwargs.get("mode", "write")
        encoding = kwargs.get("encoding", "utf-8")

        if not file_path:
            return {"success": False, "error": "No file path provided"}

        # Validate path is inside workspace
        try:
            abs_path = str(validate_path(file_path))
        except SandboxViolation as e:
            return {"success": False, "error": f"安全限制: {e}"}

        # Create directories if needed
        os.makedirs(os.path.dirname(abs_path), exist_ok=True)

        # Backup existing file
        if os.path.exists(abs_path) and mode == "write":
            backup_path = abs_path + ".bak"
            shutil.copy2(abs_path, backup_path)

        try:
            file_mode = "a" if mode == "append" else "w"
            with open(abs_path, file_mode, encoding=encoding) as f:
                f.write(content)

            return {
                "success": True,
                "file_path": abs_path,
                "bytes_written": len(content.encode(encoding)),
                "mode": mode,
                "sandbox": "workspace",
            }
        except Exception as e:
            return {"success": False, "error": str(e)}


class DirectoryScannerPlugin(PluginBase):
    """Scan directories and list files with format detection."""

    @classmethod
    def meta(cls) -> PluginMeta:
        return PluginMeta(
            name="directory_scanner",
            version="1.0.0",
            description="Scan directories, list files with format detection and metadata",
            plugin_type="tool",
            category="file",
            tags=["directory", "scan", "list", "files"],
        )

    @classmethod
    def schema(cls) -> dict:
        return {
            "type": "function",
            "function": {
                "name": "directory_scanner",
                "description": "Scan a directory and list all files with their types, sizes, and metadata. Useful for understanding project structure.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "directory": {
                            "type": "string",
                            "description": "Directory path to scan",
                        },
                        "recursive": {
                            "type": "boolean",
                            "description": "Scan recursively (default: false)",
                            "default": False,
                        },
                        "pattern": {
                            "type": "string",
                            "description": "Glob pattern to filter files, e.g. '*.py'",
                        },
                        "max_depth": {
                            "type": "integer",
                            "description": "Maximum directory depth for recursive scan",
                            "default": 5,
                        },
                        "include_hidden": {
                            "type": "boolean",
                            "description": "Include hidden files (default: false)",
                            "default": False,
                        },
                    },
                    "required": ["directory"],
                },
            },
        }

    def execute(self, **kwargs) -> dict:
        directory = kwargs.get("directory", ".")
        recursive = kwargs.get("recursive", False)
        pattern = kwargs.get("pattern")
        max_depth = kwargs.get("max_depth", 5)
        include_hidden = kwargs.get("include_hidden", False)

        # Validate path is inside workspace
        try:
            abs_dir = str(validate_path(directory))
        except SandboxViolation as e:
            return {"success": False, "error": f"安全限制: {e}"}
        if not os.path.isdir(abs_dir):
            return {"success": False, "error": f"Directory not found: {directory}"}

        files = []
        dirs = []

        try:
            if recursive:
                for root, dirnames, filenames in os.walk(abs_dir):
                    # Calculate depth
                    depth = root[len(abs_dir):].count(os.sep)
                    if depth >= max_depth:
                        dirnames.clear()
                        continue

                    # Filter hidden
                    if not include_hidden:
                        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
                        filenames = [f for f in filenames if not f.startswith(".")]

                    for d in dirnames:
                        dirs.append(os.path.join(root, d))

                    for fname in filenames:
                        fpath = os.path.join(root, fname)
                        if pattern:
                            from fnmatch import fnmatch
                            if not fnmatch(fname, pattern):
                                continue
                        files.append(self._file_info(fpath, abs_dir))
            else:
                entries = sorted(os.listdir(abs_dir))
                for entry in entries:
                    if not include_hidden and entry.startswith("."):
                        continue
                    full_path = os.path.join(abs_dir, entry)
                    if os.path.isdir(full_path):
                        dirs.append(full_path)
                    else:
                        if pattern:
                            from fnmatch import fnmatch
                            if not fnmatch(entry, pattern):
                                continue
                        files.append(self._file_info(full_path, abs_dir))

            return {
                "success": True,
                "directory": abs_dir,
                "files": files,
                "directories": [os.path.relpath(d, abs_dir) for d in dirs[:100]],
                "total_files": len(files),
                "total_dirs": len(dirs),
            }
        except Exception as e:
            return {"success": False, "error": str(e)}

    @staticmethod
    def _file_info(path: str, base_dir: str) -> dict:
        stat = os.stat(path)
        file_type = _detect_file_type(path)
        return {
            "name": os.path.basename(path),
            "path": os.path.relpath(path, base_dir),
            "abs_path": path,
            "size": stat.st_size,
            "size_human": _human_size(stat.st_size),
            "type": file_type,
            "modified": stat.st_mtime,
        }


def _human_size(size: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024:
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"
