"""Model distributed-tracing sampling strategies against a traffic profile.

The Python engine in this package is the source of truth for the project's
maths; ``web/js/engine.js`` mirrors it and both are pinned to the shared
fixture in ``shared/fixtures.json``.
"""

from .cost import PRESETS, CostModel, get_preset
from .engine import capture_probability, compare, evaluate
from .profile import Profile
from .strategy import Strategy, decide, default_strategies

__version__ = "1.0.0"

__all__ = [
    "CostModel",
    "PRESETS",
    "Profile",
    "Strategy",
    "__version__",
    "capture_probability",
    "compare",
    "decide",
    "default_strategies",
    "evaluate",
    "get_preset",
]
