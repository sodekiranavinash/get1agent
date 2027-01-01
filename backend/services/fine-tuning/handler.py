"""Fine-tuning pipeline Lambda.

Dispatches the Step Functions steps (``prepare``, ``train``, ``package``,
``register``, ``evaluate``), the ``fail`` sink and the 1-minute ``reconcile``
rule to :mod:`src.steps`.

Also reachable as a direct invoke from the scheduler-style caller, so it never
relies on API Gateway (a training job outlives the 30 s integration cap).
"""

from __future__ import annotations

from typing import Any

from src.steps import ACTIONS


def lambda_handler(event: dict[str, Any], _context: Any) -> dict[str, Any]:
    event = event if isinstance(event, dict) else {}
    action = str(event.get("action") or "").strip()
    step = ACTIONS.get(action)
    if step is None:
        return {
            "ok": False,
            "error": f"Unknown action: {action or '(none)'}",
            "actions": sorted(ACTIONS),
        }
    return step(event)
