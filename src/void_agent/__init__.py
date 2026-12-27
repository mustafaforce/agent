"""
VOID AGENT: a local coding agent powered by Ollama.

Layers, from the inside out. Imports only point inward.

domain          tool calls and their text syntax; no I/O
application     the agent loop and the ports it needs
infrastructure  adapters: Ollama, files, commands
presentation    terminal output and the prompt loop
__main__        wires the layers together
"""
