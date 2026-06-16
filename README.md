<div align="center">

# MoCobe

**Production-Grade AI Agent Platform**

[![Python](https://img.shields.io/badge/Python-3.10+-3776AB?logo=python&logoColor=white)](https://python.org)
[![Flask](https://img.shields.io/badge/Flask-3.0+-000000?logo=flask&logoColor=white)](https://flask.palletsprojects.com)
[![License](https://img.shields.io/badge/License-MIT-green)](LICENSE)

A self-evolving intelligent agent system with multi-model routing, sandboxed tool execution, skill marketplace, and real-time streaming web interface.

[Features](#features) | [Architecture](#architecture) | [Quick Start](#quick-start) | [API Reference](#api-reference) | [Skill System](#skill-system) | [Security](#security)

</div>

---

## Table of Contents

- [Overview](#overview)
- [Features](#features)
- [Architecture](#architecture)
- [Tech Stack](#tech-stack)
- [Quick Start](#quick-start)
- [Configuration](#configuration)
- [Agent System](#agent-system)
- [Plugin System](#plugin-system)
- [Skill System](#skill-system)
- [Memory & Context](#memory--context)
- [Evolution Engine](#evolution-engine)
- [Security Model](#security-model)
- [Web Frontend](#web-frontend)
- [API Reference](#api-reference)
- [Project Structure](#project-structure)
- [Research References](#research-references)
- [License](#license)

---

## Overview

MoCobe is a full-stack AI agent platform designed for production use. It combines a Flask-based backend with a real-time streaming frontend, supporting multiple LLM providers through a unified adapter pattern.

**Core Design Principles:**

- **Agent-as-a-Service** — Encapsulated agent loop with planning, execution, reflection, and verification
- **Plugin Architecture** — Hot-reloadable tool system with sandboxed execution
- **Self-Evolution** — Continuous learning from session logs to optimize agent behavior
- **Security-First** — 5-layer sandbox isolates all agent operations from the host system
- **Multi-Tenant** — Per-user workspace isolation with authentication and session management

---

## Features

### Agent Intelligence

| Feature | Description |
|---------|-------------|
| **5 Specialized Agents** | Code, Creative, Search, Analysis, General — each with tailored system prompts and tool sets |
| **LLM-Based Routing** | Task classification using the model itself, with keyword fallback for reliability |
| **ReAct Loop** | Thought → Action → Observation cycle with explicit planning before execution |
| **Self-Reflection** | After each tool call, the agent evaluates progress and adjusts strategy |
| **Adaptive Temperature** | Task-aware temperature: code=0.4, creative=0.9, search=0.3, factual=0.2 |
| **Dynamic Tool Selection** | 13 keyword groups for intelligent tool filtering based on task context |
| **Model Fallback** | Automatic provider switching on rate limits or 5xx errors |

### Research-Inspired Optimizations

| Technique | Source | What It Does |
|-----------|--------|--------------|
| **Reflexion** | Shinn et al., NeurIPS 2023 | Stores structured reflections from failed sessions, injects them into future similar tasks |
| **Chain-of-Verification (CoVe)** | Meta AI, 2024 | Post-answer verification: checks if the response actually addresses the question |
| **ADaPT** | Prasad et al., NAACL 2024 | Adaptive task decomposition — complex tasks get broken into sub-tasks, simple tasks execute directly |
| **DSPy-Style Evolution** | Stanford NLP, 2024 | Auto-generates optimization hints from session metrics and tool chain patterns |
| **ReAct** | Yao et al., ICLR 2023 | Interleaved reasoning and acting in a structured loop |

### Tool & Plugin System

- **24 Built-in Tools** across 6 categories:
  - **Workspace**: `ws_list`, `ws_read`, `ws_write`, `ws_delete`, `ws_mkdir`
  - **Code**: `code_executor`, `code_analyzer`
  - **System**: `shell`, `system_info`
  - **Web**: `web_search`, `web_fetch`, `http_request`
  - **Data**: `json_tool`, `csv_tool`, `regex_tool`, `calculator`
  - **Utility**: `diff_tool`, `text_processor`
- **Hot-Reload**: Drop a `.py` file into `plugins/`, it's loaded automatically via `watchdog`
- **Plugin Registry**: Global singleton with thread-safe tool registration
- **Tool Result Caching**: 60-second TTL cache for repeated identical calls

### Skill System

- **SKILL.md Format**: YAML frontmatter with declarative capabilities (compatible with industry-standard skill definitions)
- **Variable Substitution**: `$ARGUMENTS`, `$0`, `${SKILL_DIR}`, `${SESSION_ID}`
- **Embedded Shell Execution**: Run commands within skill prompts using `` !command `` syntax
- **Template Deployment**: Skills can bundle files that are auto-copied to the workspace
- **Slash Commands**: Type `/skill-name` in the chat input to activate
- **Auto-Detection**: The agent matches tasks to skills based on `when_to_use` criteria

### Memory & Context

- **5-Layer Context Compression**:
  1. **Microcompact** — Truncate large tool results in old messages
  2. **Snip** — Remove middle messages, keep head and tail
  3. **Collapse** — Archive large results to workspace files
  4. **Auto-Compact** — LLM-driven summarization with circuit breaker (max 3 failures)
  5. **Reactive** — Emergency compression on prompt-too-long errors
- **Cross-Session Memory Engine**: 4-phase pipeline (Orient → Gather → Consolidate → Prune)
- **Tool Chain Memory**: Successful tool sequences are recorded and suggested for similar future tasks
- **Per-Conversation CONTEXT.md**: Auto-created project context file updated throughout the session

### Web Interface

- **Real-time SSE Streaming**: Token-by-token response delivery with thinking process visualization
- **Markdown Rendering**: Full GFM support with syntax-highlighted code blocks, tables, LaTeX (KaTeX)
- **Code Block Features**: Copy button, language detection, line numbers in preview mode
- **Conversation Control**: Stop generation, retry last response, branch from any point
- **File Preview Modal**: View workspace files with IDE-style code preview
- **Skill Marketplace**: Browse, install, import/export skills via ZIP
- **Session History**: Full conversation list with search, rename, delete
- **Responsive Design**: 15 modular CSS files with design token system

### Authentication & Multi-User

- **User Registration/Login**: SHA-256 password hashing with per-user random salt
- **Session Tokens**: 30-day httpOnly cookies for persistent login
- **Per-User Isolation**: Conversations, workspaces, and data scoped by `user_id`
- **Workspace Sandboxing**: `data/workspaces/u{user_id}/{conv_id}/` directory structure

---

## Architecture

```
                          ┌─────────────────────────────┐
                          │        Web Browser           │
                          │   SPA + SSE EventSource      │
                          └──────────────┬──────────────┘
                                         │ HTTP / SSE
                          ┌──────────────▼──────────────┐
                          │       Flask Application       │
                          │  ┌────────────────────────┐  │
                          │  │    API Blueprints       │  │
                          │  │ chat│auth│models│skills  │  │
                          │  │ workspace│agents        │  │
                          │  └────────────┬───────────┘  │
                          └───────────────┼──────────────┘
                                          │
              ┌───────────────────────────▼───────────────────────────┐
              │                    Agent Router                         │
              │   ┌──────────┐   ┌──────────┐   ┌──────────┐         │
              │   │  LLM     │   │ Keyword  │   │ Fallback │         │
              │   │ Classify │   │ Match    │   │          │         │
              │   └────┬─────┘   └────┬─────┘   └────┬─────┘         │
              │        └──────────────┼──────────────┘                 │
              └───────────────────────┼───────────────────────────────┘
                                      │
     ┌────────────────────────────────┼────────────────────────────────┐
     │                                ▼                                │
     │  ┌────────┐ ┌────────┐ ┌────────┐ ┌────────┐ ┌────────┐      │
     │  │  Code  │ │Creative│ │ Search │ │Analysis│ │General │      │
     │  │ Agent  │ │ Agent  │ │ Agent  │ │ Agent  │ │ Agent  │      │
     │  └───┬────┘ └───┬────┘ └───┬────┘ └───┬────┘ └───┬────┘      │
     │      └──────────┼──────────┼──────────┼──────────┘            │
     │                 ▼                                             │
     │  ┌─────────────────────────────────────────────────────────┐  │
     │  │              Base Agent (ReAct Loop)                     │  │
     │  │                                                          │  │
     │  │  ┌──────┐  ┌───────┐  ┌──────────┐  ┌───────┐         │  │
     │  │  │Plan  │→ │Execute│→ │ Reflect  │→ │Verify │→ Answer  │  │
     │  │  │(ADaPT)│  │(Tools)│  │(Reflexion)│  │(CoVe) │         │  │
     │  │  └──────┘  └───┬───┘  └──────────┘  └───────┘         │  │
     │  │                │                                        │  │
     │  │  ┌─────────────▼─────────────────────────────────────┐  │  │
     │  │  │            Context Manager                         │  │  │
     │  │  │  Compression │ Caching │ Memory │ Tool Selection  │  │  │
     │  │  └───────────────────────────────────────────────────┘  │  │
     │  └─────────────────────────────────────────────────────────┘  │
     └───────────────────────────────────────────────────────────────┘
                                      │
     ┌────────────────────────────────▼───────────────────────────────┐
     │                     Plugin System (Hot-Reload)                  │
     │  ┌──────┐ ┌──────┐ ┌──────┐ ┌──────┐ ┌──────┐ ┌──────┐     │
     │  │workspace│ │ code │ │system│ │ web  │ │ data │ │util  │     │
     │  │  ops   │ │ exec │ │shell │ │search│ │ tools│ │ tools│     │
     │  └───┬────┘ └───┬──┘ └───┬──┘ └───┬──┘ └───┬──┘ └───┬──┘     │
     │      └──────────┴────────┴────────┴────────┴────────┘         │
     │                          │                                    │
     │              ┌───────────▼───────────┐                        │
     │              │    Security Sandbox    │                        │
     │              │ Path│Shell│Code│Env│URL│                        │
     │              └───────────────────────┘                        │
     └───────────────────────────────────────────────────────────────┘
                                      │
     ┌────────────────────────────────▼───────────────────────────────┐
     │                  Model Adapter Layer                            │
     │  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐        │
     │  │  OpenAI API  │  │  Anthropic   │  │   Custom     │        │
     │  │ (MiMo, GPT)  │  │   (Claude)   │  │ (OpenAI-compat)│      │
     │  └──────────────┘  └──────────────┘  └──────────────┘        │
     └───────────────────────────────────────────────────────────────┘
                                      │
     ┌────────────────────────────────▼───────────────────────────────┐
     │                    Data Layer (SQLite)                          │
     │  ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌──────────┐     │
     │  │conversations│ │  users   │ │experience│  │  skills  │     │
     │  └──────────┘  └──────────┘  └──────────┘  └──────────┘     │
     └───────────────────────────────────────────────────────────────┘
```

### Data Flow

```
User Input → Chat API → Agent Router → Selected Agent → Base Agent Loop
                                                          │
                    ┌─────────────────────────────────────┘
                    ▼
              ┌──────────┐     ┌───────────┐     ┌──────────┐
              │ Prepare   │────▶│ LLM Call   │────▶│ Parse    │
              │ Messages  │     │ (streaming)│     │ Response │
              │ + Tools   │     └───────────┘     └────┬─────┘
              └──────────┘                              │
                    ▲                                   │
                    │              ┌────────────────────┘
                    │              ▼
                    │     ┌───────────────┐
                    │     │ Has tool_calls?│
                    │     └───┬───────┬───┘
                    │      Yes│       │No
                    │         ▼       ▼
                    │   ┌─────────┐ ┌─────────┐
                    │   │ Execute │ │ Final   │
                    │   │ Tools   │ │ Answer  │
                    │   │ (sandbox)│ │ (CoVe)  │
                    │   └────┬────┘ └─────────┘
                    │        │
                    └────────┘
```

---

## Tech Stack

| Layer | Technology | Purpose |
|-------|-----------|---------|
| **Runtime** | Python 3.10+ | Core language |
| **Web Framework** | Flask 3.0+ | HTTP API server |
| **Real-time** | Flask-SocketIO + gevent | WebSocket/SSE support |
| **Database** | SQLite + SQLAlchemy | Conversation & user storage |
| **Model APIs** | OpenAI SDK, Anthropic SDK, httpx | LLM provider communication |
| **Embeddings** | sentence-transformers, numpy | Vector search for memory |
| **Code Safety** | RestrictedPython | Sandboxed code execution |
| **File Watching** | watchdog | Plugin hot-reload |
| **Validation** | Pydantic 2.0 | Data validation & settings |
| **Frontend** | Vanilla JavaScript | SPA (no framework dependency) |
| **Styling** | Custom CSS (15 modules) | Design token system |
| **Math Rendering** | KaTeX | LaTeX formula support |
| **Markdown** | marked.js + highlight.js | Rich text rendering |

---

## Quick Start

### Prerequisites

- Python 3.10 or higher
- pip (Python package manager)
- An API key for any OpenAI-compatible LLM provider

### Installation

```bash
# Clone the repository
git clone https://github.com/HUAYUE1024/MoCobe.git
cd MoCobe

# Install dependencies
pip install -r requirements.txt

# Start the server
python app.py
```

### First Launch

1. Open `http://localhost:5000` in your browser
2. Register an account on the login page
3. Go to **Settings** and add a model provider:
   - **Provider Name**: e.g., `mimo`
   - **API Base URL**: e.g., `https://api.example.com/v1`
   - **API Key**: Your provider's API key
   - **Default Model**: e.g., `mimo-v2.5`
4. Start chatting!

### Verify Installation

```bash
# Check server health
curl http://localhost:5000/api/models/providers

# Should return your configured providers
```

---

## Configuration

All configuration is managed through the **Settings UI** (`/pages/settings`). No `.env` files or manual config editing required.

### Model Providers

| Provider | API Format | Default Model | Notes |
|----------|-----------|---------------|-------|
| **MiMo** | OpenAI-compatible | mimo-v2.5 | Xiaomi's LLM, optimized for Chinese |
| **OpenAI** | OpenAI | gpt-4o | GPT-4o, GPT-4o-mini supported |
| **Anthropic** | Anthropic | claude-sonnet-4-20250514 | Claude family models |
| **Custom** | OpenAI-compatible | Any | Any provider with OpenAI-compatible API |

### Server Configuration

Configuration is defined in `config.py` using Pydantic dataclasses:

```python
@dataclass
class ServerConfig:
    host: str = "0.0.0.0"
    port: int = 5000
    debug: bool = True
    secret_key: str = "<auto-generated>"
```

### Model Parameters

Adjustable per-session through the Settings UI:

| Parameter | Default | Range | Description |
|-----------|---------|-------|-------------|
| `temperature` | 0.7 | 0.0-2.0 | Sampling temperature |
| `max_tokens` | 4096 | 1-128000 | Maximum response length |
| `top_p` | 0.9 | 0.0-1.0 | Nucleus sampling threshold |

---

## Agent System

### Agent Router

The router classifies incoming tasks and dispatches them to the most suitable agent:

```python
# Classification flow:
# 1. Try LLM-based classification (if available)
# 2. Fall back to keyword matching
# 3. Default to "code" agent

# Keywords → Agent mapping:
"code, debug, function, script"  → Code Agent
"write, story, creative, design" → Creative Agent
"search, find, web, news"        → Search Agent
"analyze, data, report, compare" → Analysis Agent
(anything else)                  → General Agent
```

### Base Agent Loop

Every specialized agent inherits from `BaseAgent`, which implements the core ReAct loop:

```
1. _prepare()          — Build system prompt, inject context, select tools
2. _call_model()       — Stream LLM response with tool schemas
3. Parse response      — Extract content and tool calls
4. _execute_tools()    — Run tools in sandbox, collect results
5. _self_reflect()     — Evaluate progress, adjust strategy
6. Loop back to 2      — Until answer or max iterations
7. _verify_answer()    — Chain-of-Verification check
8. Yield "done"        — With metrics and session log
```

### Key Methods

| Method | Purpose |
|--------|---------|
| `_prepare()` | Builds system prompt with workspace info, context file, chain hints, evolution hints, reflections, memory |
| `_adaptive_temperature()` | Returns optimal temperature based on task keywords |
| `_select_tools()` | Filters available tools to most relevant ones |
| `_assess_complexity()` | Classifies task as simple/medium/complex |
| `_adapt_decompose()` | Generates ADaPT-style sub-task plan for complex tasks |
| `_self_reflect()` | Post-tool reflection: tracks progress, detects stalls |
| `_verify_answer()` | CoVe verification: checks answer relevance and completeness |
| `_compress_context()` | 5-layer compression when context gets too large |
| `_record_chain()` | Saves successful tool sequences for cross-session learning |
| `_get_chain_hints()` | Retrieves relevant tool chain hints from past sessions |

### Specialized Agents

| Agent | Focus | Temperature | Key Tools |
|-------|-------|-------------|-----------|
| **Code Agent** | Software engineering | 0.4 | code_executor, code_analyzer, shell, ws_* |
| **Creative Agent** | Writing, design | 0.9 | web_search, ws_write |
| **Search Agent** | Information retrieval | 0.3 | web_search, web_fetch, http_request |
| **Analysis Agent** | Data analysis | 0.5 | code_executor, csv_tool, json_tool |
| **General Agent** | Default fallback | 0.7 | All tools |

---

## Plugin System

### Architecture

Plugins are Python modules in the `plugins/` directory. Each module registers tools via the `plugin_registry` singleton.

```python
# plugins/my_tool.py
from core.plugin_system import plugin_registry

def my_custom_tool(param: str) -> dict:
    """Custom tool implementation."""
    return {"success": True, "result": param.upper()}

# Register on import
plugin_registry.register_tool(
    name="my_custom_tool",
    func=my_custom_tool,
    description="Converts text to uppercase",
    parameters={
        "type": "object",
        "properties": {
            "param": {"type": "string", "description": "Text to convert"}
        },
        "required": ["param"]
    }
)
```

### Hot-Reload

The plugin system uses `watchdog` to monitor the `plugins/` directory:

1. **Initial Load**: All `.py` files in `plugins/` are imported on startup
2. **File Watch**: `watchdog` monitors for new/modified/deleted files
3. **Auto-Reload**: Changed files trigger re-import and tool re-registration
4. **No Restart Required**: Tools appear/disappear dynamically

### Built-in Plugins

| Plugin | File | Tools |
|--------|------|-------|
| **Workspace** | `plugins/workspace/ops.py` | `ws_list`, `ws_read`, `ws_write`, `ws_delete`, `ws_mkdir` |
| **Code Executor** | `plugins/code/executor.py` | `code_executor`, `code_analyzer` |
| **Shell** | `plugins/system/shell.py` | `shell`, `system_info` |
| **Web Search** | `plugins/web/search.py` | `web_search`, `web_fetch`, `http_request` |
| **Utilities** | `plugins/tools/utils.py` | `calculator`, `json_tool`, `csv_tool`, `regex_tool`, `diff_tool`, `text_processor` |
| **File Ops** | `plugins/file/ops.py` | File manipulation utilities |

---

## Skill System

### SKILL.md Format

Skills are defined using `SKILL.md` files with YAML frontmatter:

```markdown
---
name: web-developer
description: Full-stack web development skill
version: "1.0"
author: MoCobe
tags: [web, html, css, javascript, react]
enabled: true

# Tool permissions — only these tools are available when skill is active
allowed_tools: [ws_read, ws_write, ws_mkdir, code_executor, shell]

# Model override — use a specific model for this skill
model: ""

# Effort level — controls temperature and planning depth
effort: high          # low=0.2, medium=0.5, high=0.8, max=1.0

# Auto-detection criteria
when_to_use: >
  When the user asks to build a website, create a web app,
  work with HTML/CSS/JavaScript, or do frontend development.

# Arguments schema
arguments:
  - name: framework
    description: "Frontend framework to use"
    required: false
    default: "vanilla"

# Files to deploy to workspace when activated
files:
  - index.html
  - style.css
  - script.js
---

## Web Development Skill

You are a senior full-stack developer. When building websites:

1. Create clean, semantic HTML5 structure
2. Use modern CSS with flexbox/grid layouts
3. Write modular, well-organized JavaScript
4. Ensure responsive design for all screen sizes
5. Follow accessibility best practices

### Project Structure
\`\`\`
project/
├── index.html      # Main HTML file
├── style.css       # Stylesheet
├── script.js       # JavaScript logic
└── assets/         # Images, fonts, etc.
\`\`\`

User request: $ARGUMENTS
```

### Variable Substitution

| Variable | Description | Example |
|----------|-------------|---------|
| `$ARGUMENTS` | Full user input after skill activation | `"build a todo app with react"` |
| `$0` | Same as `$ARGUMENTS` | `"build a todo app with react"` |
| `${SKILL_DIR}` | Absolute path to skill directory | `/data/skills/web-developer` |
| `${SESSION_ID}` | Current conversation ID | `"a1b2c3d4"` |

### Embedded Shell Execution

Skills can execute shell commands within their prompts using backtick syntax:

```markdown
Current files in workspace:
\`\`\` !ls -la \`\`\`

Package.json contents:
\`\`\` !cat package.json \`\`\`
```

### Skill Management API

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/api/skills/list` | GET | List all installed skills |
| `/api/skills/install` | POST | Install skill from ZIP |
| `/api/skills/<name>` | GET | Get skill details |
| `/api/skills/<name>` | DELETE | Uninstall skill |
| `/api/skills/<name>/toggle` | POST | Enable/disable skill |

---

## Memory & Context

### 5-Layer Context Compression

When the conversation context approaches the model's token limit, the compression engine activates:

```
Layer 1: Microcompact (every iteration)
├── Truncate tool results > 500 chars in messages older than 3 turns
└── Keeps first 200 + last 200 chars

Layer 2: Snip (when message count > 20)
├── Remove middle messages, keep first 5 + last 10
└── Preserve system prompt and recent context

Layer 3: Collapse (when total tokens > 80% budget)
├── Archive large tool results to workspace files
└── Replace with "See: workspace/file.txt" references

Layer 4: Auto-Compact (when tokens > 90% budget)
├── LLM-driven summarization of old conversation
└── Circuit breaker: stops after 3 consecutive failures

Layer 5: Reactive (on prompt-too-long API error)
└── Emergency compression: aggressive snip + microcompact
```

### Cross-Session Memory Engine

The memory engine runs periodically (every hour) to consolidate knowledge:

```
Phase 1: Orient
├── Scan data/memory_knowledge/ directory
└── Index existing memory files

Phase 2: Gather
├── Read recent session logs from data/experience/
└── Extract key insights, patterns, decisions

Phase 3: Consolidate
├── Merge related knowledge into topic files
├── Update data/memory_knowledge/topics/*.md
└── Create daily summary in data/memory_knowledge/daily/

Phase 4: Prune
├── Remove duplicate entries
├── Update index file
└── Trim files exceeding size limits
```

### Session Logging

Every agent run produces a structured log directory:

```
data/experience/
└── 20260617_143022_create-a-todo-app/
    ├── meta.json           # Summary: prompt, model, tokens, duration, tool chain
    ├── response.md         # Final answer text
    ├── events.jsonl        # Raw SSE events (full conversation)
    └── tools/
        ├── 001_ws_list.txt   # Tool input args + output
        ├── 002_ws_write.txt
        └── 003_code_executor.txt
```

**meta.json structure:**
```json
{
  "timestamp": "2026-06-17T14:30:22+08:00",
  "prompt": "create a todo app with react",
  "model": "mimo-v2.5",
  "agent": "code",
  "duration_seconds": 45.2,
  "tool_count": 8,
  "tool_summary": ["ws_list(OK)", "ws_write(OK)", "code_executor(OK)"],
  "files_read": {"package.json": {"reads": 1, "lines": 20}},
  "files_written": {"src/App.jsx": {"lines_written": 85}},
  "token_usage": {"input": 12500, "output": 3200},
  "answer_length": 1250,
  "error": null
}
```

---

## Evolution Engine

The evolution engine implements a DSPy-inspired self-optimization loop:

### How It Works

```
Session Logs (data/experience/)
        │
        ▼
┌───────────────────┐
│  analyze_sessions() │  ← Reads last 50 session meta.json files
│                     │
│  • Task type classification (math/code/creative/general)
│  • Success rate by task type
│  • Tool frequency analysis
│  • Good tool chain extraction
│  • Failure pattern detection
│  • Agent speed comparison
└────────┬──────────┘
         │
         ▼
┌───────────────────┐
│  generate_hints()   │  ← Creates optimization hints
│                     │
│  • Performance summary
│  • Most used tools
│  • Successful tool chains
│  • Failures by task type
│  • Task-specific recommendations
└────────┬──────────┘
         │
         ▼
┌───────────────────┐
│  evolution_hints.md │  ← Injected into system prompt
└───────────────────┘
```

### Trigger Conditions

- **Auto-trigger**: Every 5 new sessions
- **Minimum sessions**: 3 (skips if fewer)
- **Background execution**: Runs in daemon thread, doesn't block responses

### Reflexion Memory

Failed sessions generate structured reflections stored in `data/reflections.jsonl`:

```json
{
  "timestamp": 1718612345.0,
  "prompt": "create a todo app with react",
  "task_type": "code",
  "reflection": "[code] create a todo app: 代码任务但回答中未包含代码或创建文件; 确保代码写入工作区文件并验证",
  "tools_used": ["ws_list", "ws_write"]
}
```

When a similar task appears, relevant reflections are injected into the system prompt:

```markdown
## 过往反思记录 (Reflexion Memory)
以下是类似任务中积累的经验教训，请参考避免重复错误：
1. [code] create a todo app: 代码任务但回答中未包含代码或创建文件; 确保代码写入工作区文件并验证
```

---

## Security Model

### 5-Layer Sandbox

All agent tool executions pass through a 5-layer security sandbox:

```
Layer 1: Path Validation (validate_path)
├── Rejects absolute paths (C:\, /etc/, etc.)
├── Blocks path traversal (../, ..\)
├── Prevents access outside workspace root
└── Normalizes path separators

Layer 2: Shell Filtering (validate_shell_command)
├── Blocks 20+ dangerous patterns:
│   rm -rf, sudo, curl|bash, wget|sh
│   $(), ``, eval(), exec()
│   chmod 777, /dev/null redirects
├── Whitelist approach for production
└── Logs all blocked attempts

Layer 3: Code Analysis (validate_code)
├── Blocks dangerous Python imports:
│   os.system, subprocess, ctypes
│   open('/'), __import__
├── AST-level analysis for RestrictedPython
└── Prevents file system escape

Layer 4: Environment Sanitization (sanitize_env)
├── Removes sensitive env vars:
│   *API_KEY*, *SECRET*, *TOKEN*
│   *PASSWORD*, *CREDENTIAL*
├── Passes through safe vars only
└── Applied before shell execution

Layer 5: URL Validation (validate_url)
├── Blocks localhost/127.0.0.1
├── Blocks private IP ranges (10.x, 192.168.x)
├── Blocks file:// and data: protocols
└── Prevents SSRF attacks
```

### Authentication

| Feature | Implementation |
|---------|---------------|
| Password Hashing | SHA-256 with 16-byte random salt |
| Session Tokens | 32-byte hex, stored in httpOnly cookies |
| Token Expiry | 30 days |
| Cookie Flags | httpOnly, SameSite=Lax |
| Password Policy | Minimum 6 characters |

### Data Isolation

```
data/
├── workspaces/
│   ├── u1/                    # User 1's workspaces
│   │   ├── conv-abc123/       # Conversation 1
│   │   └── conv-def456/       # Conversation 2
│   ├── u2/                    # User 2's workspaces
│   └── _default/              # Shared default workspace
├── users.db                   # User accounts (isolated)
└── memory.db                  # Conversations (filtered by user_id)
```

---

## Web Frontend

### Architecture

The frontend is a vanilla JavaScript SPA with no framework dependencies:

```
static/
├── index.html              # SPA shell + routing
├── style.css               # Global styles + imports
├── chat.js                 # Core chat logic (~1100 lines)
├── common.js               # Shared utilities (API calls, auth, markdown)
├── img/
│   └── logo.png            # MoCobe logo
├── css/
│   ├── tokens.css          # Design tokens (colors, spacing, typography)
│   ├── base.css            # Reset, layout, scrollbar
│   ├── sidebar.css         # Collapsible conversation sidebar
│   ├── messages.css        # Message bubbles, avatars
│   ├── chat-content.css    # Markdown rendering, code blocks, tables
│   ├── input-box.css       # Input area, slash commands, stop button
│   ├── reasoning.css       # Thinking process panel
│   ├── dropdown.css        # Custom select dropdowns
│   ├── components.css      # Buttons, forms, badges
│   ├── preview.css         # File preview modal
│   ├── preview-code.css    # IDE-style code preview
│   ├── skills.css          # Skill marketplace cards
│   ├── auth.css            # Login/register page
│   ├── select.css          # Model/provider selectors
│   └── sidebar.css         # Sidebar-specific styles
└── pages/
    ├── agents.html          # Agent configuration
    ├── history.html         # Conversation history
    ├── login.html           # Login/register
    ├── settings.html        # Model provider settings
    ├── skills.html          # Skill marketplace
    └── workspace.html       # File workspace browser
```

### SSE Event Types

The chat interface processes these Server-Sent Events:

| Event | Data | Description |
|-------|------|-------------|
| `conversation` | `{id, title}` | Conversation created/loaded |
| `routing` | `{agent, reason}` | Agent selection result |
| `thinking` | `{content, iteration}` | Agent reasoning step |
| `content` | `{content}` | Response text chunk |
| `tool_call` | `{id, name, args}` | Tool invocation |
| `tool_result` | `{name, result}` | Tool execution result |
| `question` | `{question, options}` | Agent asking user a question |
| `error` | `{error}` | Error message |
| `done` | `{answer, metrics}` | Response complete with metrics |

### Response Metrics

Every completed response includes performance metrics:

```json
{
  "elapsed_seconds": 12.5,
  "iterations": 4,
  "tools_called": 6,
  "tools_succeeded": 5,
  "tools_failed": 1,
  "tool_success_rate": "83%",
  "files_created": 2,
  "answer_length": 1250,
  "temperature_used": 0.4,
  "complexity": "medium",
  "tool_chain": ["ws_list", "ws_write", "code_executor", "shell"]
}
```

---

## API Reference

### Authentication

| Endpoint | Method | Body | Description |
|----------|--------|------|-------------|
| `/api/auth/register` | POST | `{username, password}` | Create account |
| `/api/auth/login` | POST | `{username, password}` | Login, returns cookie |
| `/api/auth/logout` | POST | — | Clear session |
| `/api/auth/me` | GET | — | Get current user |
| `/api/auth/profile` | POST | `{display_name, ...}` | Update profile |
| `/api/auth/password` | POST | `{old_password, new_password}` | Change password |

### Chat

| Endpoint | Method | Body | Description |
|----------|--------|------|-------------|
| `/api/chat/send` | POST | `{content, images?, conversation_id?, agent?, model?, provider?, auto_route?}` | Send message, returns SSE stream |
| `/api/chat/stop/<conv_id>` | POST | — | Stop active generation |
| `/api/chat/retry/<conv_id>` | POST | — | Retry last response |
| `/api/chat/answer/<conv_id>` | POST | `{answer}` | Submit answer to agent question |
| `/api/chat/sessions` | GET | — | List conversations |
| `/api/chat/history/<conv_id>` | GET | — | Get conversation messages |
| `/api/chat/session/<conv_id>` | DELETE | — | Delete conversation |
| `/api/chat/session/<conv_id>/rename` | POST | `{title}` | Rename conversation |
| `/api/chat/session/<conv_id>/branch` | POST | `{message_index, title}` | Branch from point |
| `/api/chat/search` | GET | `?q=query` | Search conversations |
| `/api/chat/clear-all` | POST | — | Delete all conversations |
| `/api/chat/logs` | GET | — | List session logs |

### Models

| Endpoint | Method | Body | Description |
|----------|--------|------|-------------|
| `/api/models/providers` | GET | — | List configured providers |
| `/api/models/providers` | POST | `{name, api_key, api_base_url, default_model}` | Add provider |
| `/api/models/providers/<name>` | DELETE | — | Remove provider |
| `/api/models/providers/<name>/test` | POST | — | Test connection |
| `/api/models/parameters` | GET | — | Get model parameters |
| `/api/models/parameters` | POST | `{temperature, max_tokens, top_p}` | Update parameters |

### Skills

| Endpoint | Method | Body | Description |
|----------|--------|------|-------------|
| `/api/skills/list` | GET | — | List all skills |
| `/api/skills/install` | POST | multipart/form-data | Install from ZIP |
| `/api/skills/<name>` | GET | — | Get skill details |
| `/api/skills/<name>` | DELETE | — | Uninstall skill |
| `/api/skills/<name>/toggle` | POST | `{enabled}` | Enable/disable |

### Workspace

| Endpoint | Method | Body | Description |
|----------|--------|------|-------------|
| `/api/workspace/files` | GET | `?path=` | List workspace files |
| `/api/workspace/file` | GET | `?path=` | Read file content |
| `/api/workspace/file` | POST | `{path, content}` | Write file |
| `/api/workspace/file` | DELETE | `?path=` | Delete file |

---

## Project Structure

```
MoCobe/
├── app.py                          # Flask application entry point
├── config.py                       # Pydantic configuration dataclasses
├── requirements.txt                # Python dependencies
│
├── agents/                         # Agent implementations
│   ├── __init__.py
│   ├── base.py                     # Base agent: ReAct loop, 20+ optimizations (~1700 lines)
│   ├── router.py                   # LLM + keyword task routing
│   └── specialized/
│       ├── __init__.py
│       └── code_agent.py           # Code-specialized agent
│
├── api/                            # Flask API blueprints
│   ├── __init__.py
│   ├── agents.py                   # Agent management endpoints
│   ├── auth.py                     # Authentication endpoints
│   ├── chat.py                     # Chat + SSE streaming endpoints
│   ├── models.py                   # Model provider CRUD endpoints
│   ├── skills.py                   # Skill management endpoints
│   └── workspace.py                # Workspace file endpoints
│
├── core/                           # Core systems
│   ├── __init__.py
│   ├── context_compression.py      # 5-layer context compression engine
│   ├── evolution.py                # Self-evolution + Reflexion memory
│   ├── experience.py               # Experience recording & retrieval
│   ├── memory_engine.py            # Cross-session knowledge consolidation
│   ├── plugin_system.py            # Hot-reloadable plugin registry
│   ├── sandbox.py                  # 5-layer security sandbox
│   ├── session_logger.py           # Structured session logging
│   ├── state.py                    # Global workspace state
│   ├── streaming.py                # SSE event formatting
│   └── timezone.py                 # Timezone utilities
│
├── memory/                         # Conversation memory
│   ├── __init__.py
│   └── manager.py                  # SQLite-backed conversation manager
│
├── models/                         # Model adapter layer
│   ├── __init__.py
│   ├── base_adapter.py             # Abstract model adapter interface
│   ├── openai_adapter.py           # OpenAI-compatible + Anthropic adapters
│   ├── registry.py                 # Dynamic provider registry
│   ├── tool_enhancer.py            # Tool schema enhancement
│   └── user.py                     # User model (SQLite, auth)
│
├── plugins/                        # Tool plugins (hot-reloadable)
│   ├── __init__.py
│   ├── code/
│   │   ├── __init__.py
│   │   └── executor.py             # Python code execution
│   ├── file/
│   │   └── ops.py                  # File manipulation
│   ├── system/
│   │   ├── __init__.py
│   │   └── shell.py                # Shell command execution
│   ├── tools/
│   │   ├── __init__.py
│   │   └── utils.py                # Calculator, JSON, CSV, regex, diff
│   ├── web/
│   │   ├── __init__.py
│   │   └── search.py               # Web search & fetch
│   └── workspace/
│       └── ops.py                  # Workspace file operations
│
├── skills/                         # Skill system
│   ├── __init__.py
│   ├── manager.py                  # Skill lifecycle management
│   └── skill_parser.py             # SKILL.md YAML frontmatter parser
│
├── static/                         # Web frontend (vanilla JS SPA)
│   ├── index.html                  # SPA entry point
│   ├── style.css                   # Global stylesheet
│   ├── chat.js                     # Core chat logic (~1100 lines)
│   ├── common.js                   # Shared utilities
│   ├── img/
│   │   └── logo.png
│   ├── css/                        # Modular CSS (15 files)
│   │   ├── tokens.css              # Design tokens
│   │   ├── base.css                # Reset & layout
│   │   ├── sidebar.css
│   │   ├── messages.css
│   │   ├── chat-content.css        # Markdown rendering
│   │   ├── input-box.css
│   │   ├── reasoning.css
│   │   ├── dropdown.css
│   │   ├── components.css
│   │   ├── preview.css
│   │   ├── preview-code.css
│   │   ├── skills.css
│   │   ├── auth.css
│   │   ├── select.css
│   │   └── main.css
│   └── pages/                      # Sub-pages
│       ├── agents.html
│       ├── history.html
│       ├── login.html
│       ├── settings.html
│       ├── skills.html
│       └── workspace.html
│
├── data/                           # Runtime data (gitignored)
│   ├── providers.json              # Model provider configs + API keys
│   ├── parameters.json             # Model parameters
│   ├── users.db                    # User accounts (SQLite)
│   ├── memory.db                   # Conversations (SQLite)
│   ├── experience/                 # Session logs
│   ├── reflections.jsonl           # Reflexion memory
│   ├── evolution_hints.md          # Auto-generated optimization hints
│   ├── evolution_log.jsonl         # Evolution run history
│   ├── memory_knowledge/           # Cross-session knowledge
│   ├── skills/                     # Installed skills
│   ├── vectors/                    # Vector embeddings
│   └── workspaces/                 # Per-user workspaces
│       ├── u1/                     # User 1
│       ├── u2/                     # User 2
│       └── _default/               # Shared default
│
└── .gitignore                      # Excludes data/, __pycache__/, etc.
```

---

## Research References

| Paper | Authors | Venue | Key Contribution |
|-------|---------|-------|-----------------|
| **Reflexion** | Shinn et al. | NeurIPS 2023 | Verbal reinforcement learning — agents learn from natural language self-critique |
| **Chain-of-Verification (CoVe)** | Meta AI | 2024 | Post-response verification through self-generated questions |
| **ADaPT** | Prasad et al. | NAACL 2024 | As-needed decomposition — only decompose when a sub-task is too complex |
| **ReAct** | Yao et al. | ICLR 2023 | Synergizing reasoning and acting in language models |
| **DSPy** | Khattab et al. | Stanford NLP | Programming (not prompting) language models with declarative modules |
| **LATS** | Zhou et al. | 2023 | Language Agent Tree Search — MCTS-style planning for agents |
| **ReWOO** | Xu et al. | 2023 | Decoupling reasoning from observations for efficiency |
| **Self-Refine** | Madaan et al. | NeurIPS 2023 | Iterative self-refinement through self-feedback |
| **Toolformer** | Schick et al. | NeurIPS 2023 | Teaching language models to use tools autonomously |

---

## License

MIT License

Copyright (c) 2026 HUAYUE1024

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
