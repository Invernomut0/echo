"""How the REM phase moves the weights of the specialist agents.

Fitness is what happened in the turns each agent took part in: answers that failed or were
voted down count against it, answers voted up in its favour. Until there are enough such
turns nothing moves. The previous version scored agents by the author of the memories, which
is always "pipeline": every variant scored the same and the weights wandered at random.
"""

from __future__ import annotations

import json
import logging
import random
from collections.abc import Sequence
from typing import TYPE_CHECKING

from echo.core.types import AgentRole
from echo.plasticity.thermodynamics import boltzmann_sample, compute_temperature

if TYPE_CHECKING:
    from echo.core.turn_metrics import TurnMetricRow
    from echo.core.types import MetaState

logger = logging.getLogger(__name__)

N_CANDIDATES: int = 5        # number of weight variants to evaluate
SIGMA: float = 0.08          # Gaussian std-dev for mutations
WEIGHT_MIN: float = 0.10     # clip lower bound (matches PlasticityAdapter)
WEIGHT_MAX: float = 2.00     # clip upper bound
MIN_JUDGED: int = 3          # judged turns an agent needs before it is credited


def _clip(value: float) -> float:
    return max(WEIGHT_MIN, min(WEIGHT_MAX, value))


def credit(turns: Sequence[TurnMetricRow]) -> dict[str, float]:
    """Mean outcome (-1…1) of the judged turns each agent took part in, minus the average.

    A turn is judged when it failed or was voted. Agents with too few are left out.
    """
    outcomes: dict[str, list[float]] = {}
    for turn in turns:
        value = -1.0 if turn.error else float(turn.rating or 0)
        if value:
            for agent in json.loads(turn.agents):
                outcomes.setdefault(agent, []).append(value)
    means = {a: sum(v) / len(v) for a, v in outcomes.items() if len(v) >= MIN_JUDGED}
    average = sum(means.values()) / len(means) if means else 0.0
    return {agent: mean - average for agent, mean in means.items()}


class WeightEvolution:
    """Evolves ``MetaState.agent_weights`` through fitness-guided mutation."""

    def evolve(
        self,
        current_weights: dict[str, float],
        credits: dict[str, float],
        meta_state: MetaState | None = None,
    ) -> dict[str, float]:
        """Return the weight changes to apply, {} when nothing sets the agents apart.

        Selection is sampled at the cognitive temperature: exploratory when ECHO is
        aroused, close to the best variant when it is calm.
        """
        if not any(credits.values()):
            return {}
        baseline: dict[str, float] = {role.value: 1.0 for role in AgentRole}
        baseline.update(current_weights or {})
        candidates = [baseline] + [self._mutate(baseline, credits) for _ in range(N_CANDIDATES)]
        scores = [self._fitness(c, credits) for c in candidates]
        best = max(scores)
        spread = (best - min(scores)) or 1.0
        temperature = compute_temperature(meta_state) if meta_state is not None else 0.0
        chosen: dict[str, float] = boltzmann_sample(  # type: ignore[assignment]
            candidates, [(best - s) / spread for s in scores], temperature
        )
        deltas = {
            agent: round(chosen[agent] - baseline[agent], 5)
            for agent in credits if abs(chosen[agent] - baseline[agent]) > 1e-6
        }
        logger.info("WeightEvolution: T=%.3f credits=%s deltas=%s", temperature, credits, deltas)
        return deltas

    @staticmethod
    def _fitness(weights: dict[str, float], credits: dict[str, float]) -> float:
        return sum(weights.get(agent, 1.0) * value for agent, value in credits.items())

    @staticmethod
    def _mutate(weights: dict[str, float], credits: dict[str, float]) -> dict[str, float]:
        """A copy with noise on the agents there is evidence about, and only on those."""
        return {
            agent: _clip(w + random.gauss(0.0, SIGMA)) if agent in credits else w
            for agent, w in weights.items()
        }
