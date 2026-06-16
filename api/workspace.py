"""
Workspace API - Per-conversation isolated file management.
"""
import os
import json
import shutil
from pathlib import Path
from flask import Blueprint, request, jsonify, send_file

from config import BASE_DIR

workspace_bp = Blueprint("workspace", __name__)

WORKSPACES_ROOT = BASE_DIR / "data" / "workspaces"
WORKSPACES_ROOT.mkdir(parents=True, exist_ok=True)

# Default shared workspace for browsing
DEFAULT_WORKSPACE = BASE_DIR / "workspace"
DEFAULT_WORKSPACE.mkdir(parents=True, exist_ok=True)


def _get_ws(conv_id: str = None) -> Path:
    """Get workspace path for a conversation (with user isolation)."""
    # Get current user for path isolation
    user_id = 0
    try:
        from api.auth import get_current_user
        user = get_current_user()
        if user:
            user_id = user.id
    except Exception:
        pass

    if conv_id:
        if user_id:
            ws = WORKSPACES_ROOT / f"u{user_id}" / conv_id
        else:
            ws = WORKSPACES_ROOT / conv_id
        ws.mkdir(parents=True, exist_ok=True)
        return ws
    return DEFAULT_WORKSPACE


def _safe_path(rel_path: str, ws: Path) -> Path:
    # Treat "/" or empty as workspace root
    if not rel_path or rel_path == "/" or rel_path == ".":
        return ws.resolve()
    # Strip leading slash to prevent absolute path resolution
    rel_path = rel_path.lstrip("/")
    abs_path = (ws / rel_path).resolve()
    if not str(abs_path).startswith(str(ws.resolve())):
        raise ValueError("Path traversal not allowed")
    return abs_path


def _file_info(path: Path, base: Path) -> dict:
    stat = path.stat()
    ext = path.suffix.lower()
    text_exts = {'.py', '.js', '.ts', '.html', '.css', '.json', '.yaml', '.yml',
                 '.md', '.txt', '.csv', '.xml', '.sh', '.sql', '.go', '.rs',
                 '.java', '.c', '.cpp', '.h', '.toml', '.cfg', '.ini', '.log'}
    return {
        "name": path.name,
        "path": str(path.relative_to(base)).replace("\\", "/"),
        "is_dir": path.is_dir(),
        "size": stat.st_size if path.is_file() else 0,
        "size_human": _human(stat.st_size) if path.is_file() else "-",
        "ext": ext,
        "is_text": ext in text_exts,
        "modified": stat.st_mtime,
    }


def _human(size: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024:
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


def _esc_html(text: str) -> str:
    """Escape HTML special characters."""
    return (text
            .replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
            .replace('"', "&quot;"))


@workspace_bp.route("/api/workspace/list", methods=["GET"])
def list_files():
    rel_path = request.args.get("path", "")
    conv_id = request.args.get("conv_id", "")
    ws = _get_ws(conv_id)
    try:
        target = _safe_path(rel_path, ws) if rel_path else ws
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    if not target.exists() or not target.is_dir():
        return jsonify({"error": "Not found"}), 404
    items = []
    try:
        for entry in sorted(target.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
            if entry.name.startswith('.'):
                continue
            items.append(_file_info(entry, ws))
    except PermissionError:
        return jsonify({"error": "Permission denied"}), 403
    return jsonify({"path": rel_path or "", "items": items, "total": len(items), "workspace": str(ws)})


@workspace_bp.route("/api/workspace/read", methods=["GET"])
def read_file():
    rel_path = request.args.get("path", "")
    conv_id = request.args.get("conv_id", "")
    if not rel_path or rel_path == "/" or rel_path == ".":
        return jsonify({"error": "Path required (cannot read directory as file)"}), 400
    ws = _get_ws(conv_id)
    try:
        target = _safe_path(rel_path, ws)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    if not target.exists() or not target.is_file():
        return jsonify({"error": "Not found"}), 404
    try:
        size = target.stat().st_size
        ext = target.suffix.lower()

        # --- DOCX: convert to HTML for preview ---
        if ext == '.docx':
            try:
                import docx
                import tempfile, shutil
                # python-docx can't handle Chinese filenames on Windows
                # Copy to temp file with safe name
                tmp = tempfile.NamedTemporaryFile(suffix='.docx', delete=False)
                tmp.close()
                shutil.copy2(str(target), tmp.name)
                try:
                    doc = docx.Document(tmp.name)
                finally:
                    os.unlink(tmp.name)
                html_parts = []
                for para in doc.paragraphs:
                    text = para.text.strip()
                    if not text:
                        continue
                    style = para.style.name if para.style else ''
                    if 'Heading 1' in style:
                        html_parts.append(f'<h1>{_esc_html(text)}</h1>')
                    elif 'Heading 2' in style:
                        html_parts.append(f'<h2>{_esc_html(text)}</h2>')
                    elif 'Heading 3' in style:
                        html_parts.append(f'<h3>{_esc_html(text)}</h3>')
                    elif 'List' in style:
                        html_parts.append(f'<li>{_esc_html(text)}</li>')
                    else:
                        # Check for bold/italic runs
                        parts = []
                        for run in para.runs:
                            t = _esc_html(run.text)
                            if run.bold:
                                t = f'<strong>{t}</strong>'
                            if run.italic:
                                t = f'<em>{t}</em>'
                            parts.append(t)
                        html_parts.append(f'<p>{"".join(parts)}</p>')
                # Handle tables
                for table in doc.tables:
                    html_parts.append('<table>')
                    for i, row in enumerate(table.rows):
                        cells = [_esc_html(cell.text) for cell in row.cells]
                        tag = 'th' if i == 0 else 'td'
                        html_parts.append('<tr>' + ''.join(f'<{tag}>{c}</{tag}>' for c in cells) + '</tr>')
                    html_parts.append('</table>')
                html = '\n'.join(html_parts) if html_parts else '<p><em>Empty document</em></p>'
                return jsonify({
                    "path": rel_path,
                    "content": html,
                    "lines": len(html_parts),
                    "size": size,
                    "is_binary": False,
                    "is_html": True,
                    "ext": ext,
                })
            except ImportError:
                return jsonify({
                    "path": rel_path,
                    "content": f"[DOCX file: {_human(size)}]\nInstall python-docx to preview: pip install python-docx",
                    "lines": 0, "size": size, "is_binary": True, "ext": ext,
                })
            except Exception as e:
                return jsonify({
                    "path": rel_path,
                    "content": f"[DOCX parse error: {e}]",
                    "lines": 0, "size": size, "is_binary": True, "ext": ext,
                })

        # --- Images: return as base64 for preview ---
        if ext in {'.png', '.jpg', '.jpeg', '.gif', '.bmp', '.webp', '.svg', '.ico'}:
            import base64
            with open(str(target), 'rb') as f:
                b64 = base64.b64encode(f.read()).decode()
            mime = {
                '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg',
                '.gif': 'image/gif', '.bmp': 'image/bmp', '.webp': 'image/webp',
                '.svg': 'image/svg+xml', '.ico': 'image/x-icon',
            }.get(ext, 'image/png')
            return jsonify({
                "path": rel_path,
                "content": f'<img src="data:{mime};base64,{b64}" style="max-width:100%;border-radius:8px">',
                "lines": 0, "size": size, "is_binary": False, "is_html": True, "ext": ext,
            })

        # --- Other binary files: metadata only ---
        binary_exts = {
            '.doc', '.xlsx', '.xls', '.pptx', '.ppt', '.pdf',
            '.zip', '.rar', '.7z', '.tar', '.gz',
            '.mp3', '.wav', '.ogg', '.flac', '.aac',
            '.mp4', '.avi', '.mkv', '.mov', '.wmv',
            '.exe', '.dll', '.so', '.dylib',
            '.bin', '.dat', '.db', '.sqlite',
            '.pyc', '.pyo', '.class', '.o',
        }
        if ext in binary_exts:
            return jsonify({
                "path": rel_path,
                "content": f"[Binary file: {ext}]\nSize: {_human(size)}\nDownload to view.",
                "lines": 0, "size": size, "is_binary": True, "ext": ext,
            })

        # Text file: try to read as UTF-8
        content = target.read_text(encoding="utf-8", errors="replace")
        return jsonify({
            "path": rel_path,
            "content": content,
            "lines": content.count("\n") + 1,
            "size": size,
            "is_binary": False,
            "ext": ext,
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@workspace_bp.route("/api/workspace/upload", methods=["POST"])
def upload_file():
    """Upload a file via FormData (handles binary files correctly)."""
    if 'file' not in request.files:
        return jsonify({"error": "No file provided"}), 400

    file = request.files['file']
    conv_id = request.form.get('conv_id', '')

    if not file.filename:
        return jsonify({"error": "No filename"}), 400

    ws = _get_ws(conv_id)
    target = ws / file.filename
    target.parent.mkdir(parents=True, exist_ok=True)

    try:
        file.save(str(target))
        return jsonify({
            "success": True,
            "path": file.filename,
            "size": target.stat().st_size,
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@workspace_bp.route("/api/workspace/write", methods=["POST"])
def write_file():
    data = request.get_json()
    if not data:
        return jsonify({"error": "No data"}), 400
    rel_path = data.get("path", "")
    content = data.get("content", "")
    mode = data.get("mode", "write")
    conv_id = data.get("conv_id", "")
    if not rel_path:
        return jsonify({"error": "Path required"}), 400
    ws = _get_ws(conv_id)
    try:
        target = _safe_path(rel_path, ws)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() and mode == "write":
        shutil.copy2(target, str(target) + ".bak")
    try:
        with open(target, "a" if mode == "append" else "w", encoding="utf-8") as f:
            f.write(content)
        return jsonify({"success": True, "path": rel_path, "size": target.stat().st_size})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@workspace_bp.route("/api/workspace/delete", methods=["POST"])
def delete_file():
    data = request.get_json()
    rel_path = data.get("path", "")
    conv_id = data.get("conv_id", "")
    if not rel_path:
        return jsonify({"error": "Path required"}), 400
    ws = _get_ws(conv_id)
    try:
        target = _safe_path(rel_path, ws)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    if not target.exists():
        return jsonify({"error": "Not found"}), 404
    try:
        if target.is_dir():
            shutil.rmtree(target)
        else:
            target.unlink()
        return jsonify({"success": True, "deleted": rel_path})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@workspace_bp.route("/api/workspace/mkdir", methods=["POST"])
def make_dir():
    data = request.get_json()
    rel_path = data.get("path", "")
    conv_id = data.get("conv_id", "")
    if not rel_path:
        return jsonify({"error": "Path required"}), 400
    ws = _get_ws(conv_id)
    try:
        target = _safe_path(rel_path, ws)
        target.mkdir(parents=True, exist_ok=True)
        return jsonify({"success": True, "path": rel_path})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@workspace_bp.route("/api/workspace/download", methods=["GET"])
def download_file():
    """Download a file from the workspace."""
    rel_path = request.args.get("path", "")
    conv_id = request.args.get("conv_id", "")
    if not rel_path:
        return jsonify({"error": "Path required"}), 400
    ws = _get_ws(conv_id)
    try:
        target = _safe_path(rel_path, ws)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    if not target.exists() or not target.is_file():
        return jsonify({"error": "Not found"}), 404
    return send_file(str(target), as_attachment=True, download_name=target.name)
