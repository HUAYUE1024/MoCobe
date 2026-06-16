# MoCobe

> Production-grade AI Agent Platform with multi-model support, self-evolution, and professional web UI.

MoCobe is an intelligent agent system that routes tasks to specialized agents, executes tools in a sandboxed environment, and continuously improves itself through evolutionary learning.

## Features

### Agent System
- **5 Specialized Agents** — Code, Creative, Search, Analysis, General, each optimized for specific task types
- **Intelligent Routing** — LLM + keyword-based task classification with auto-routing
- **Self-Reflection** — Reflexion-style persistent memory that learns from failures across sessions
- **Chain-of-Verification (CoVe)** — Automatic answer verification before delivery
- **ADaPT Decomposition** — Complex tasks are adaptively broken into sub-tasks
- **Evolution Engine** — Auto-analyzes session logs to generate optimization hints (DSPy-inspired)

### Tool & Plugin System
- **24 Built-in Tools** — File ops, code execution, shell, web search, calculator, JSON, regex, etc.
- **Hot-Reloadable Plugins** — Drop files into `plugins/`, changes apply without restart
- **Per-Tool Sandboxing** — 5-layer security: path validation, shell filtering, code analysis, env sanitization, URL restrictions

### Skill System
- **SKILL.md Format** — YAML frontmatter with declarative capabilities
- **Variable Substitution** — `$ARGUMENTS`, `$0`, `${SKILL_DIR}`, `${SESSION_ID}`
- **Slash Commands** — Type `/skill-name` in chat to activate skills
- **Template Deployment** — Skills can bundle template files auto-deployed to workspace

### Memory & Context
- **5-Layer Context Compression** — microcompact → snip → collapse → auto-compact → reactive
- **Cross-Session Memory** — Consolidated knowledge persisted across conversations
- **Per-User Workspace Isolation** — `data/workspaces/u{user_id}/{conv_id}/`
- **Session Logging** — Structured logs for every agent run (Meta-Harness inspired)

### Web UI
- **Real-time SSE Streaming** — Token-by-token response with thinking process visualization
- **Markdown + Code Rendering** — Syntax-highlighted code blocks with copy button
- **Stop/Retry/Branch** — Full conversation control
- **Skill Marketplace** — Browse, install, and manage skills
- **Multi-User Auth** — SHA-256 hashed passwords with session tokens

## Architecture

```
┌─────────────────────────────────────────────────┐
│                   Web UI (SPA)                   │
│         HTML + CSS + JS (SSE streaming)          │
└──────────────────────┬──────────────────────────┘
                       │ HTTP / SSE
┌──────────────────────▼──────────────────────────┐
│                  Flask API Layer                  │
│    chat │ auth │ models │ skills │ workspace     │
└──────────────────────┬──────────────────────────┘
                       │
┌──────────────────────▼──────────────────────────┐
│               Agent Router (LLM)                 │
│         Classify → Select Agent → Dispatch        │
└──────┬───────┬───────┬───────┬───────┬──────────┘
       │       │       │       │       │
   ┌───▼───┐┌──▼──┐┌───▼──┐┌──▼───┐┌──▼──┐
   │ Code  ││Crea ││Search││Analy ││Gen  │
   │ Agent ││tive ││Agent ││sis   ││eral │
   └───┬───┘└──┬──┘└───┬──┘└──┬───┘└──┬──┘
       │       │       │       │       │
┌──────▼───────▼───────▼───────▼───────▼──────────┐
│              Base Agent (ReAct Loop)              │
│  Plan → Execute → Reflect → Verify → Respond     │
└──────────────────────┬──────────────────────────┘
                       │
┌──────────────────────▼──────────────────────────┐
│              Plugin System (24 Tools)             │
│   ws_read │ ws_write │ shell │ code_exec │ ...   │
└──────────────────────┬──────────────────────────┘
                       │
┌──────────────────────▼──────────────────────────┐
│           Model Adapters (OpenAI-compat)          │
│        MiMo │ OpenAI │ Anthropic │ Custom        │
└─────────────────────────────────────────────────┘
```

## Quick Start

### Prerequisites
- Python 3.10+
- An API key for any OpenAI-compatible provider (MiMo, OpenAI, Anthropic, etc.)

### Install

```bash
git clone https://github.com/HUAYUE1024/MoCobe.git
cd MoCobe
pip install -r requirements.txt
```

### Run

```bash
python app.py
```

Open `http://localhost:5000` in your browser. On first launch, you'll be prompted to:
1. Create an account
2. Add a model provider (API key + endpoint)

### Configuration

All configuration is done through the **Settings UI** at `/pages/settings`. No `.env` files needed.

**Supported providers:**
| Provider | API Format | Models |
|----------|-----------|--------|
| MiMo | OpenAI-compatible | mimo-v2.5 |
| OpenAI | OpenAI | gpt-4o, gpt-4o-mini |
| Anthropic | Anthropic | claude-sonnet-4-20250514 |
| Custom | OpenAI-compatible | Any |

## Project Structure

```
MoCobe/
├── app.py                  # Flask entry point
├── config.py               # Configuration dataclasses
├── requirements.txt        # Python dependencies
├── agents/                 # Agent implementations
│   ├── base.py             # Base agent (ReAct + 20 optimizations)
│   ├── router.py           # Task routing
│   └── specialized/        # Specialized agents
├── api/                    # Flask API blueprints
│   ├── chat.py             # SSE streaming chat
│   ├── auth.py             # Authentication
│   ├── models.py           # Model provider management
│   ├── skills.py           # Skill CRUD
│   └── workspace.py        # File workspace
├── core/                   # Core systems
│   ├── evolution.py        # Self-evolution engine
│   ├── session_logger.py   # Structured logging
│   ├── context_compression.py  # 5-layer compression
│   ├── sandbox.py          # Security sandbox
│   ├── plugin_system.py    # Hot-reload plugins
│   └── memory_engine.py    # Cross-session memory
├── models/                 # Model adapters
│   ├── base_adapter.py     # Abstract interface
│   ├── openai_adapter.py   # OpenAI/Anthropic
│   └── registry.py         # Dynamic provider registry
├── plugins/                # Tool plugins
│   ├── code/               # Code execution
│   ├── file/               # File operations
│   ├── system/             # Shell commands
│   ├── tools/              # Utilities
│   ├── web/                # Web search
│   └── workspace/          # Workspace ops
├── skills/                 # Skill system
│   ├── manager.py          # Skill manager
│   └── skill_parser.py     # SKILL.md parser
├── memory/                 # Conversation memory
│   └── manager.py          # SQLite-backed manager
└── static/                 # Web frontend
    ├── index.html          # SPA entry
    ├── chat.js             # Chat logic
    ├── common.js           # Shared utilities
    ├── css/                # Modular CSS (15 files)
    └── pages/              # Sub-pages
```

## Agent Optimizations

MoCobe's base agent implements techniques from recent research:

| Technique | Paper | Implementation |
|-----------|-------|----------------|
| **Reflexion** | Shinn et al., NeurIPS 2023 | Persistent reflection memory across sessions |
| **Chain-of-Verification** | Meta, 2024 | Post-answer self-verification |
| **ADaPT** | Prasad et al., NAACL 2024 | Adaptive task decomposition |
| **ReAct** | Yao et al., 2022 | Thought → Action → Observation loop |
| **DSPy-style Evolution** | Stanford NLP | Auto-optimization from session metrics |

Additional optimizations:
- Adaptive temperature (code=0.4, creative=0.9, search=0.3)
- Dynamic tool selection (13 keyword groups)
- Self-reflection after each tool call
- Verification nudge before final answer
- Circuit breaker for context compression (max 3 failures)
- Tool result caching (60s TTL)
- Model fallback on rate limits

## Skill Format

Skills use SKILL.md with YAML frontmatter:

```markdown
---
name: my-skill
description: Does something useful
allowed_tools: [ws_read, ws_write, code_executor]
model: mimo-v2.5
effort: high
when_to_use: When the user asks to do X
---

Your skill prompt here. Use $ARGUMENTS for user input.
```

Install skills by dropping folders into `data/skills/` or using the Skills UI.

## Security

- **5-Layer Sandbox** — Path traversal prevention, shell command filtering, code analysis, env sanitization, URL restrictions
- **Per-User Isolation** — Workspaces, conversations, and data isolated by user ID
- **Session Tokens** — httpOnly cookies with 30-day expiry
- **No Secrets in Code** — All API keys stored via Settings UI, never in source

## Tech Stack

| Layer | Technology |
|-------|-----------|
| Backend | Python 3.10+, Flask, Flask-SocketIO |
| Database | SQLite (conversation memory, user accounts) |
| Models | OpenAI-compatible API (MiMo default) |
| Frontend | Vanilla JS SPA, SSE streaming |
| Styling | Modular CSS (15 files, design tokens) |
| Security | RestrictedPython, path sandbox, shell filter |

## License

MIT
