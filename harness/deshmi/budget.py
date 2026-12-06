"""Per-question generation budget (competition rule: <=15 calls, <=12,000 generated tokens)."""
from __future__ import annotations

from dataclasses import dataclass, field

MAX_CALLS = 15
MAX_TOKENS = 12_000


class BudgetExceeded(RuntimeError):
    pass


@dataclass
class Budget:
    question_id: str
    max_calls: int = MAX_CALLS
    max_tokens: int = MAX_TOKENS
    calls: int = 0
    tokens: int = 0
    log: list[dict] = field(default_factory=list)

    @property
    def tokens_left(self) -> int:
        return self.max_tokens - self.tokens

    @property
    def calls_left(self) -> int:
        return self.max_calls - self.calls

    def reserve(self, max_tokens: int) -> int:
        """Call BEFORE generating. Returns the max_tokens to request (clipped to what is left).
        Raises when no call or no token is left, so a call can never overrun the cap."""
        if self.calls >= self.max_calls:
            raise BudgetExceeded(f"{self.question_id}: call cap {self.max_calls} reached")
        if self.tokens_left <= 0:
            raise BudgetExceeded(f"{self.question_id}: token cap {self.max_tokens} reached")
        return min(int(max_tokens), self.tokens_left)

    def charge(self, n_tokens: int, purpose: str = "") -> None:
        """Call AFTER generating with the real generated-token count."""
        self.calls += 1
        self.tokens += int(n_tokens)
        self.log.append({"call": self.calls, "tokens": int(n_tokens), "total": self.tokens,
                         "purpose": purpose})
        if self.calls > self.max_calls or self.tokens > self.max_tokens:
            raise BudgetExceeded(f"{self.question_id}: overrun calls={self.calls} tokens={self.tokens}")

    def summary(self) -> dict:
        return {"question_id": self.question_id, "calls": self.calls, "tokens": self.tokens,
                "max_calls": self.max_calls, "max_tokens": self.max_tokens, "log": self.log}
