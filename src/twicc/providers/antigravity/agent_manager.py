"""Read-only agent manager: Antigravity sessions can be read, not driven, in phase 1.

The base watcher and several shared services look the provider's manager up by key, so one has
to exist. It owns no agent: creating one fails with a clear error until the live-execution phase.
"""

from __future__ import annotations

from typing import Any, ClassVar

from twicc.agent import BaseAgent, BaseAgentManager
from twicc.core.enums import Provider


class AntigravityAgentManager(BaseAgentManager):
    provider: ClassVar[Provider] = Provider.ANTIGRAVITY

    async def _create_agent(
        self, session_id: str, project_id: str, cwd: str, *, resume: bool, settings, **kwargs: Any,
    ) -> BaseAgent:
        raise NotImplementedError("Antigravity sessions are read-only: TwiCC cannot start an agent for them yet")
