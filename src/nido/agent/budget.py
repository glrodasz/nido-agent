"""Per-turn caps on model calls and tool calls, enforced in ADK callbacks so they also hold
under `adk web`."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


class LlmBudgetExceededError(RuntimeError):
    pass


# Invocations remembered at once: enough for overlapping turns under `adk web`, small enough that
# finished ones fall off without explicit cleanup.
MAX_TRACKED_INVOCATIONS = 256


@dataclass
class LlmBudget:
    max_calls: int
    _calls: dict[str, int] = field(default_factory=dict)

    def before_model(self, callback_context: Any, llm_request: Any) -> None:
        invocation = str(getattr(callback_context, "invocation_id", "") or "")
        used = self._calls.get(invocation, 0)
        if used >= self.max_calls:
            raise LlmBudgetExceededError(f"NIDO_MAX_LLM_CALLS={self.max_calls} reached this turn")
        self._calls.pop(invocation, None)
        self._calls[invocation] = used + 1
        # Dicts keep insertion order, and the line above moves this invocation to the end: drop the
        # least recently used ones.
        while len(self._calls) > MAX_TRACKED_INVOCATIONS:
            del self._calls[next(iter(self._calls))]
        return None


# Tool calls one turn may make. The model call cap does not bound them: one model call can ask
# for ten look-ups at once ("check these one by one: ..."), each a round of TMDB and OMDb calls.
MAX_TOOL_CALLS = 6


@dataclass
class ToolBudget:
    max_calls: int = MAX_TOOL_CALLS
    _calls: dict[str, int] = field(default_factory=dict)

    def before_tool(self, tool: Any, args: dict[str, Any], tool_context: Any) -> dict | None:
        """None lets the tool run; past the cap the model gets an error instead of a result."""
        invocation = str(getattr(tool_context, "invocation_id", "") or "")
        used = self._calls.pop(invocation, 0)
        self._calls[invocation] = used + 1
        while len(self._calls) > MAX_TRACKED_INVOCATIONS:
            del self._calls[next(iter(self._calls))]
        if used >= self.max_calls:
            return {"error": f"Only {self.max_calls} searches per question: answer with these."}
        return None
