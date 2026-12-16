"""A budget for one run, enforced in code: model calls, dollars and seconds.

The loop asks spent() before every model call. The model is never asked to watch
its own spending: it cannot count its calls, and it does not know what they cost.
"""
import os
import time
from dataclasses import dataclass, field


@dataclass
class Budget:
    # The defaults can be changed for one command: docker compose exec -e MAX_STEPS=2 app ...
    max_steps: int = field(default_factory=lambda: int(os.environ.get("MAX_STEPS", "14")))      # model calls in one run
    max_usd: float = field(default_factory=lambda: float(os.environ.get("MAX_USD", "0.02")))    # dollars in one run
    max_seconds: float = 120.0
    steps: int = 0
    usd: float = 0.0
    started: float = field(default_factory=time.monotonic)

    def spent(self) -> str | None:
        """None while there is budget left; otherwise which limit was reached."""
        if self.steps >= self.max_steps:
            return "budget_steps"
        if self.usd >= self.max_usd:
            return "budget_usd"
        if time.monotonic() - self.started >= self.max_seconds:
            return "budget_seconds"
        return None

    def charge(self, cost_usd: float) -> None:
        """Call once after every model call, with what the provider said it cost."""
        self.steps += 1
        self.usd += cost_usd
