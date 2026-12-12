"""Token counts -> USD, using the data-driven price table.

Money is stored as integer **micro-USD** (1e-6 USD) everywhere it is persisted, per
the engineering conventions ("integer minor units, never floats"). A route call on
Claude Haiku costs single-digit cents per *thousand* calls, so USD cents would lose
all resolution; micro-USD keeps 4 significant digits on a $0.000003 request.
"""

from __future__ import annotations

import functools
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from backend.app.providers.base import TokenUsage

__all__ = ["Cost", "PriceTable", "MICRO_USD", "get_price_table", "usd_to_micro"]

_log = logging.getLogger(__name__)

MICRO_USD = 1_000_000
"""Micro-USD per USD (the integer unit money is stored in)."""

DEFAULT_PRICE_PATH = Path("config/model_prices.yaml")


def usd_to_micro(usd: float) -> int:
    """Convert a USD float to integer micro-USD (rounded half-up)."""
    return int(round(usd * MICRO_USD))


@dataclass(frozen=True)
class Cost:
    """The cost of one model call.

    Attributes:
        model: Model id.
        input_tokens: Billed input tokens.
        output_tokens: Billed output tokens.
        micro_usd: Total cost in integer micro-USD.
        price_version: The price-table version/date used, for reproducibility.
    """

    model: str
    input_tokens: int
    output_tokens: int
    micro_usd: int
    price_version: str

    @property
    def usd(self) -> float:
        """Return the cost in USD (for display only; never for arithmetic)."""
        return self.micro_usd / MICRO_USD

    def to_dict(self) -> dict[str, Any]:
        """Return the JSON/DB form."""
        return {
            "model": self.model,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cost_micro_usd": self.micro_usd,
            "price_version": self.price_version,
        }


class PriceTable:
    """Price table loaded from YAML, with a safe fallback for unknown models.

    Args:
        models: ``model_id -> {"input": per_1m, "output": per_1m}``.
        default_input: Fallback input price per 1M tokens.
        default_output: Fallback output price per 1M tokens.
        version: Table version/date stamped on every cost.
    """

    def __init__(
        self,
        models: dict[str, dict[str, float]],
        *,
        default_input: float = 15.0,
        default_output: float = 75.0,
        version: str = "unknown",
    ) -> None:
        self._models = models
        self._default_input = default_input
        self._default_output = default_output
        self.version = version

    @property
    def models(self) -> dict[str, dict[str, float]]:
        """Return the raw price map (read-only use: reporting/tests)."""
        return dict(self._models)

    def price_for(self, model: str) -> tuple[float, float]:
        """Return ``(input_per_1m, output_per_1m)`` for a model id.

        Unknown models fall back to the table's conservative default (the most
        expensive tier) so an unlisted model can never silently look cheap.

        Args:
            model: Model id as reported by the provider.

        Returns:
            A ``(input, output)`` price pair in USD per 1M tokens.
        """
        entry = self._models.get(model)
        if entry is None:
            _log.warning(
                "model %r is not in the price table; using the conservative default",
                model,
            )
            return self._default_input, self._default_output
        return float(entry.get("input", self._default_input)), float(
            entry.get("output", self._default_output)
        )

    def cost(self, usage: TokenUsage) -> Cost:
        """Price one usage record.

        Args:
            usage: Token usage produced by a provider call.

        Returns:
            The :class:`Cost` in integer micro-USD.
        """
        input_price, output_price = self.price_for(usage.model)
        micro = (usage.input_tokens * input_price + usage.output_tokens * output_price) * (
            MICRO_USD / 1_000_000
        )
        return Cost(
            model=usage.model,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            micro_usd=int(round(micro)),
            price_version=self.version,
        )

    @classmethod
    def load(cls, path: Path = DEFAULT_PRICE_PATH) -> PriceTable:
        """Load a price table from YAML, falling back to built-in defaults.

        A missing PyYAML dependency or a missing file must not stop the service, so
        this degrades to an empty table with the conservative defaults and logs.

        Args:
            path: Path to ``model_prices.yaml``.

        Returns:
            A :class:`PriceTable`.
        """
        try:
            import yaml
        except ImportError:
            _log.warning("PyYAML not installed; using default model prices")
            return cls({}, version="defaults")
        if not path.is_file():
            _log.warning("price table %s not found; using defaults", path)
            return cls({}, version="defaults")
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if not isinstance(raw, dict) or not isinstance(raw.get("models", {}), dict):
            _log.warning("price table %s is malformed; using defaults", path)
            return cls({}, version="defaults")
        models = {
            str(name): {
                str(key): float(value)
                for key, value in (values or {}).items()
                if isinstance(value, (int, float))
            }
            for name, values in raw["models"].items()
            if isinstance(values, dict)
        }
        fallbacks = raw.get("fallbacks")
        if not isinstance(fallbacks, dict):
            fallbacks = {}
        return cls(
            models,
            default_input=float(fallbacks.get("_default_input", 15.0)),
            default_output=float(fallbacks.get("_default_output", 75.0)),
            version=str(raw.get("retrieved", "unknown")),
        )


@functools.lru_cache(maxsize=4)
def get_price_table(path: Path = DEFAULT_PRICE_PATH) -> PriceTable:
    """Return a cached price table for ``path``."""
    return PriceTable.load(path)
