from collections.abc import Callable
from threading import Event
from typing import Any
import numpy as np

class FitCancelled(Exception):
    pass

def bounded_int(payload: dict[str, Any], key: str, default: int, low: int, high: int) -> int:
    value = payload.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{key} must be an integer")
    if not low <= value <= high:
        raise ValueError(f"{key} must be between {low} and {high}")
    return value

def run_fit(
    payload: dict[str, Any], cancelled: Event, progress: Callable[[int, int], None]
) -> dict[str, Any]:
    points = bounded_int(payload, "points", 80, 20, 500)
    steps = bounded_int(payload, "steps", 30, 5, 100)
    step_ms = bounded_int(payload, "step_ms", 100, 0, 250)
    x = np.linspace(-2.0, 2.0, points)
    y = 0.8 * x * x - 1.4 * x + 0.35 + np.random.default_rng(42).normal(0, 0.035, points)
    for completed in range(steps):
        if cancelled.wait(step_ms / 1000):
            raise FitCancelled
        progress(completed + 1, steps)
    if cancelled.is_set():
        raise FitCancelled
    coefficients = np.polyfit(x, y, 2)
    fitted = np.polyval(coefficients, x)
    stride = max(1, points // 12)
    return {
        "coefficients": coefficients.tolist(),
        "rmse": float(np.sqrt(np.mean((fitted - y) ** 2))),
        "points": points,
        "sample": {"x": np.round(x[::stride], 4).tolist(), "y": np.round(fitted[::stride], 4).tolist()},
    }
