# VOID Agent

A coding agent for your terminal that runs on a local [Ollama](https://ollama.com) model. Describe a task, and it reads your code, edits files, and runs commands to complete it. Every change and every command needs your approval.

Your code and prompts go only to your Ollama server, which runs on your own machine by default.

> **Status:** early version. The automated tests use a scripted model, and the agent has not yet been checked against a real Ollama model. Try it on a project that is under version control.

## Contents

- [Features](#features)
- [Requirements](#requirements)
- [Installation](#installation)
- [Usage](#usage)
- [Safety](#safety)
- [How it works](#how-it-works)
- [Architecture](#architecture)
- [Configuration](#configuration)
- [Development](#development)
- [Troubleshooting](#troubleshooting)
- [Known limits](#known-limits)
- [License](#license)

## Features

- Lists, reads and searches the files in a project
- Creates files and makes small, targeted edits
- Runs scripts and shell commands, then uses the output to decide the next step
- Shows the full diff or command before asking for approval
- Backs up a file before changing it
- Remembers the conversation until you clear it or exit

## Requirements

- Python 3.9 or newer
- [Ollama](https://ollama.com/download), running, with at least one chat model
- For running scripts: the matching program, such as `node` for `.js` files

## Installation

1. Start Ollama. The desktop app does this for you; otherwise run:

   ```bash
   ollama serve
   ```

2. In another terminal, download the default model:

   ```bash
   ollama pull qwen2.5-coder:7b
   ```

3. Clone the repository and install the agent in a virtual environment:

   ```bash
   git clone https://github.com/mustafaforce/agent.git
   cd agent
   python3 -m venv .venv
   source .venv/bin/activate
   pip install .
   ```

## Usage

Go to the project you want to work on, then start the agent:

```bash
cd ~/code/my-project
void-agent
```

You can also start it with `python -m void_agent`. Add `--debug` to print a full traceback when an unexpected error occurs.

The agent uses `qwen2.5-coder:7b` if it is installed, and otherwise the first model Ollama lists.

### Example tasks

```text
Read this directory and explain the codebase
Find all TODO comments in src/
Fix the bug in utils.py and run the tests
Refactor app.py to use async/await
```

### Commands

| Command | What it does |
|---|---|
| `/model <name>` | Switch to another Ollama model |
| `/dir <path>` | Change the working directory |
| `/clear` | Clear the conversation |
| `/history` | Show the number of messages and steps |
| `/help` | Show commands and example tasks |
| `exit`, `quit`, `q` | Exit |

Press `Ctrl+C` during a task to stop it and return to the prompt.

### Approving an action

When the agent wants to change a file or run something, it shows exactly what it will do:

```text
╭────────────── Write app.py ──────────────╮
│ --- app.py                               │
│ +++ app.py                               │
│ @@ -1 +1 @@                              │
│ -print("helo")                           │
│ +print("hello")                          │
╰──────────────────────────────────────────╯
Allow? (y/N):
```

Type `y` or `yes` to allow it. Any other answer declines, and the agent is told to try another way.

## Safety

| Protection | Detail |
|---|---|
| Approval | Required for every write, patch, script and shell command. Reading and searching do not ask. |
| Path limits | File tools reject paths outside the working directory, including links that lead outside it. |
| Visible text | Hidden control characters are shown in approval prompts, so they cannot disguise a command. |
| Backups | The previous version of a file is saved in `.void_backups/` next to it. |
| Time limit | Commands stop after 30 seconds, along with any processes they started. |

**An approved command is not sandboxed.** Path limits apply to the file tools only. A shell command or script you approve runs with your full user permissions, so read it before you type `y`.

The agent can read any file in the working directory without asking, including `.env`. The contents go to the model.

### Restoring a backup

There is no undo command yet. Copy the backup over the file yourself:

```bash
ls .void_backups
cp .void_backups/app.py.20261227-142530-123456.bak app.py
```

You may want to add `.void_backups/` to your project's `.gitignore`.

## How it works

1. Your task and the working directory are sent to the model with instructions that describe the tools.
2. The model replies with a short explanation and one tool call.
3. The agent parses the call, asks for approval if needed, and runs it.
4. The result, including any error, goes back to the model.
5. Steps 2 to 4 repeat until the model writes `DONE` or the task reaches 20 steps.

Tool calls are plain text, so the model does not need built-in tool calling support. If a reply contains several calls, only the first one runs.

### Tools

| Tool | What it does | Asks first |
|---|---|---|
| `READ_DIR` | Lists files and sizes in a directory tree | No |
| `READ_FILE` | Reads a file; only the first 200 lines if it is over 100 KB | No |
| `SEARCH_CODE` | Searches code files for text, ignoring case | No |
| `WRITE_FILE` | Creates or overwrites a file | Yes |
| `PATCH_FILE` | Replaces the first match of a block of text | Yes |
| `RUN_CODE` | Runs a `.py`, `.js`, `.ts`, `.sh`, `.rb` or `.php` file | Yes |
| `RUN_SHELL` | Runs a shell command in the working directory | Yes |

Folders such as `.git`, `node_modules`, `.venv`, `dist` and `build` are skipped when listing and searching.

## Architecture

The code follows clean architecture. Imports only point inward, and `tests/test_architecture.py` enforces this.

```text
src/void_agent/
├── domain/                 Tool calls and their text syntax; no I/O
│   ├── tool_call.py          ToolCall, ToolError
│   └── parser.py             Finds and parses tool calls in replies
├── application/            The agent loop; depends only on domain
│   ├── agent.py              Agent
│   ├── ports.py              ChatModel, ToolExecutor and AgentView interfaces
│   └── prompt.py             System prompt
├── infrastructure/         Adapters for the outside world
│   ├── ollama_model.py       Ollama client
│   ├── workspace.py          Path limits
│   ├── file_tools.py         Read, search, write and patch
│   ├── command_tools.py      Scripts and shell commands
│   └── toolbox.py            Routes tool calls to the right tool
├── presentation/           Terminal interface
│   ├── console_view.py       Output and approval prompts
│   └── repl.py               Slash commands and input loop
└── __main__.py             Creates the parts and connects them
```

```mermaid
flowchart TD
    main["__main__"] --> presentation
    main --> infrastructure
    main --> application
    presentation --> application
    infrastructure --> application
    infrastructure --> domain
    application --> domain
```

### Extending it

**Add a model provider:** write a class with a `reply(messages)` method that raises `ModelError` on failure, as `ChatModel` in `ports.py` describes. Then use it in `__main__.py`.

**Add another interface:** implement `AgentView` from `ports.py`, provide a function that asks for approval, and connect both in `__main__.py`.

**Add a tool:**

1. Add its name to `CALL_LINE` in `domain/parser.py`.
2. Describe it in `application/prompt.py`.
3. Implement it in `infrastructure/` and register it in `toolbox.py`. Call `self._approve` before anything that changes files or runs code.
4. Give it a color and icon in `presentation/console_view.py`.
5. Add tests.

## Configuration

There is no configuration file yet. These values are constants in the code:

| Setting | Default | Location |
|---|---|---|
| `DEFAULT_MODEL` | `qwen2.5-coder:7b` | `__main__.py` |
| `MAX_STEPS` | 20 per task | `application/agent.py` |
| `COMMAND_TIMEOUT` | 30 seconds | `infrastructure/command_tools.py` |
| `MAX_FILE_SIZE_KB` | 100 | `infrastructure/file_tools.py` |
| `IGNORED_DIRS`, `IGNORED_FILES` | See file | `infrastructure/file_tools.py` |
| `temperature`, `num_predict` | 0.3, 2048 tokens | `infrastructure/ollama_model.py` |

To use an Ollama server at another address, set the `OLLAMA_HOST` environment variable. Your code and prompts then go to that server.

## Development

Install the project in editable mode with its development tools:

```bash
pip install -e '.[dev]'
```

Run the tests:

```bash
pytest
```

Run the linter:

```bash
ruff check .
```

The tests do not need Ollama. A scripted model drives the real agent loop, parser, tools and terminal output against temporary folders.

## Troubleshooting

| Problem | Fix |
|---|---|
| `Ollama Not Running` | Start the Ollama app or run `ollama serve`, then try again. |
| `Model '...' not found` | Run `ollama pull <name>`, or switch with `/model <name>`. |
| `No tool call detected` keeps appearing | The model is not following the tool format. Try a larger or code-focused model. |
| `Reached max steps` | Split the task into smaller ones, or type `continue`. |
| `Command timed out` | The command took over 30 seconds. Run it yourself, or raise `COMMAND_TIMEOUT`. |
| `outside the working directory` | Use `/dir` to switch to the folder that contains the file. |

## Known limits

- Long conversations can exceed the model's context window, and older messages may be lost. Use `/clear` between unrelated tasks.
- Replies are limited to 2048 tokens, so writing a large file in one step can fail. The agent reports this and leaves the file unchanged.
- Commands cannot ask for input, and long-running programs such as development servers are stopped at the time limit.
- Replies appear all at once instead of streaming.

## License

[MIT](LICENSE)
