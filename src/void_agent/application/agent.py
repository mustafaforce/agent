"""The agent loop: ask the model, run its tool call, feed the result back."""

from __future__ import annotations

from void_agent.application.ports import AgentView, ChatModel, ModelError, ToolExecutor
from void_agent.application.prompt import SYSTEM_PROMPT
from void_agent.domain.parser import parse_tool_call

MAX_STEPS = 20


class Agent:
    def __init__(self, model: ChatModel, tools: ToolExecutor, view: AgentView):
        self.model = model
        self.tools = tools
        self._view = view
        self.reset()

    def reset(self) -> None:
        """Forget the conversation."""
        self.messages: list[dict[str, str]] = []
        self.steps_taken = 0
        self.tools_used: list[str] = []

    def run_task(self, task: str) -> None:
        """Work on a task until it is done, the model fails, or steps run out."""
        if not self.messages:
            self._remember("system", SYSTEM_PROMPT)
        self._remember("user", f"Working directory: {self.tools.root}\n\nTask: {task}")
        self._view.task_started()

        for step in range(1, MAX_STEPS + 1):
            self.steps_taken += 1
            self._view.step_started(step)
            try:
                with self._view.thinking(step):
                    reply = self.model.reply(self.messages)
            except ModelError as e:
                self._view.model_failed(str(e))
                break

            self._remember("assistant", reply)
            call = parse_tool_call(reply)
            self._view.reasoning(call.reasoning if call else reply, step)

            if call is None:
                self._view.tool_missing()
                self._remember(
                    "user", "Please make a tool call to proceed, or write DONE if finished."
                )
                continue
            if call.name == "DONE":
                self._view.task_completed(step)
                break

            self.tools_used.append(call.name)
            self._view.tool_started(call.name)
            result = self.tools.execute(call)
            self._view.tool_finished(call.name, result)
            self._remember("user", f"Tool result:\n{result}\n\nContinue with the task.")
        else:
            self._view.step_limit_reached(MAX_STEPS)

        self._view.task_ended(self.tools_used)

    def _remember(self, role: str, content: str) -> None:
        self.messages.append({"role": role, "content": content})
