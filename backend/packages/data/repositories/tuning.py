"""Fine-tuning repository: tunes, usage counters, limits and warm state.

Keys (single table — one item per entity, small metadata only):

    USER#<userId> / TUNE#<tuneId>            one tune (status, metrics, refs)
    USER#<userId> / TUNE#<tuneId> / EVENT#…  stage timeline for that tune
    USER#<userId> / #QUOTA                   *usage counters + per-user limits*
    PLATFORM#TUNING / #LIMITS                platform-wide defaults (admin, all users)
    PLATFORM#TUNING / FAMILY#<family>        warmth for one base family

Two deliberate choices:

* **Usage counters live on the existing quota item**, not a new table, and are
  atomic ``ADD``s (the same pattern as ``quotas.adjust_counters``).
* **Warm state is per family, not per tune.** An adapter inference component
  borrows its base component's compute, so an adapter cannot serve while the
  base has zero copies — one tenant's warm-up therefore serves everyone on that
  base, and warmth has to be modelled once per family.

Limits resolution order (highest wins), implemented in
``core.tuning.merge_limits``:

    code defaults  <  platform defaults  <  per-user override
"""

from __future__ import annotations

import time
from typing import Any
from uuid import uuid4

from data.client import now_iso, table
from data.keys import (
    QUOTA_SK,
    TUNE_PREFIX,
    TUNING_FAMILY_PREFIX,
    TUNING_PLATFORM_PK,
    TUNING_PLATFORM_SK,
    tune_event_sk,
    tune_sk,
    tuning_family_sk,
    user_pk,
)

# Stage vocabulary shared with the UI.
STATUSES = (
    "queued",
    "preparing",
    "training",
    "packaging",
    "registering",
    "evaluating",
    "ready",
    "failed",
    "cancelled",
)
ACTIVE_STATUSES = frozenset(
    {"queued", "preparing", "training", "packaging", "registering", "evaluating"}
)
BILLABLE_STATUSES = frozenset({"training", "packaging", "registering", "evaluating"})

_PLATFORM_CACHE: dict[str, Any] = {"at": 0.0, "limits": None}
_PLATFORM_TTL_SECONDS = 15.0


class TuneLimitExceeded(Exception):
    """A per-user fine-tuning limit would be exceeded."""


# ---------------------------------------------------------------------------
# Tunes
# ---------------------------------------------------------------------------


def new_tune_id() -> str:
    return f"tune_{uuid4().hex[:16]}"


def _status_bucket(status: str) -> str:
    """GSI3 partition for a status: active tunes are queried by the reconciler."""
    return "TUNESTATUS#active" if status in ACTIVE_STATUSES else "TUNESTATUS#closed"


def list_active_tunes(*, limit: int = 25) -> list[dict[str, Any]]:
    """Tunes that still need a step, across users — one GSI3 Query, never a Scan.

    This is what lets the 1-minute reconciler drive the pipeline without Step
    Functions: locally (Floci has no SageMaker to emit events for) and in a
    single-Lambda deployment alike.
    """
    from data.keys import GSI3

    response = table().query(
        IndexName="byStatus",
        KeyConditionExpression="#pk = :pk",
        ExpressionAttributeNames={"#pk": GSI3[0]},
        ExpressionAttributeValues={":pk": "TUNESTATUS#active"},
        Limit=max(1, int(limit)),
    )
    return response.get("Items") or []


def _dynamo(value: Any) -> Any:
    """Coerce floats to ``Decimal`` (boto3 refuses float attributes)."""
    from decimal import Decimal

    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, dict):
        return {key: _dynamo(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_dynamo(item) for item in value]
    return value


def create_tune(
    sub: str,
    *,
    tune_id: str,
    name: str,
    base_id: str,
    family: str,
    tier: str,
    preset: str,
    epochs: int,
    dataset: dict[str, Any],
    estimate: dict[str, Any],
) -> dict[str, Any]:
    """Write the tune as ``queued``. One PutItem, no read-modify-write."""
    timestamp = now_iso()
    item: dict[str, Any] = {
        "pk": user_pk(sub),
        "sk": tune_sk(tune_id),
        "entity": "tune",
        # GSI3 `byStatus`: one global queue of tunes that still need work, so
        # the reconciler can advance them without a Scan (and without Step
        # Functions in local dev).
        "gsi3pk": _status_bucket("queued"),
        "gsi3sk": timestamp,
        "tuneId": tune_id,
        "userId": sub,
        "name": str(name or "").strip()[:80] or "Untitled tune",
        "status": "queued",
        "stage": "queued",
        "baseId": base_id,
        "family": family,
        "tier": tier,
        "preset": preset,
        "epochs": int(epochs),
        "dataset": _dynamo(dataset),
        "estimate": _dynamo(estimate),
        "metrics": {},
        "createdAt": timestamp,
        "updatedAt": timestamp,
    }
    table().put_item(
        Item=item,
        ConditionExpression="attribute_not_exists(pk)",
    )
    return item


def get_tune(sub: str, tune_id: str) -> dict[str, Any] | None:
    response = table().get_item(Key={"pk": user_pk(sub), "sk": tune_sk(tune_id)})
    item = response.get("Item")
    if not item or item.get("deletedAt"):
        return None
    return item


def list_tunes(sub: str, *, limit: int = 50) -> list[dict[str, Any]]:
    """The caller's tunes, newest first — one Query on the base table."""
    items: list[dict[str, Any]] = []
    kwargs: dict[str, Any] = {
        "KeyConditionExpression": "pk = :pk AND begins_with(sk, :prefix)",
        # Event rows share the TUNE# prefix, and a soft delete keeps the row:
        # filter to live tunes only.
        "FilterExpression": "entity = :entity AND attribute_not_exists(deletedAt)",
        "ExpressionAttributeValues": {
            ":pk": user_pk(sub),
            ":prefix": TUNE_PREFIX,
            ":entity": "tune",
        },
    }
    while True:
        response = table().query(**kwargs)
        items.extend(response.get("Items") or [])
        last = response.get("LastEvaluatedKey")
        if not last:
            break
        kwargs["ExclusiveStartKey"] = last
    return sorted(items, key=lambda i: i.get("createdAt") or "", reverse=True)[:limit]


def update_tune(sub: str, tune_id: str, **fields: Any) -> dict[str, Any] | None:
    """Patch a tune. Only the fields given are written; ``None`` is ignored."""
    updates = {key: _dynamo(value) for key, value in fields.items() if value is not None}
    if not updates:
        return get_tune(sub, tune_id)
    updates["updatedAt"] = now_iso()
    if "status" in updates:
        # Keep the GSI3 queue in step with the status in the same write.
        updates["gsi3pk"] = _status_bucket(str(updates["status"]))
        updates["gsi3sk"] = updates["updatedAt"]
    names: dict[str, str] = {}
    values: dict[str, Any] = {}
    sets: list[str] = []
    for index, (key, value) in enumerate(updates.items()):
        name = f"#f{index}"
        placeholder = f":v{index}"
        names[name] = key
        values[placeholder] = value
        sets.append(f"{name} = {placeholder}")
    response = table().update_item(
        Key={"pk": user_pk(sub), "sk": tune_sk(tune_id)},
        UpdateExpression="SET " + ", ".join(sets),
        ExpressionAttributeNames=names,
        ExpressionAttributeValues=values,
        ConditionExpression="attribute_exists(pk)",
        ReturnValues="ALL_NEW",
    )
    return response.get("Attributes")


def set_status(
    sub: str, tune_id: str, status: str, *, stage: str | None = None, **fields: Any
) -> dict[str, Any] | None:
    if status not in STATUSES:
        raise ValueError(f"Unknown tune status: {status}")
    return update_tune(sub, tune_id, status=status, stage=stage or status, **fields)


def delete_tune(sub: str, tune_id: str) -> dict[str, Any] | None:
    """Soft-delete: the item is marked so S3 cleanup can run asynchronously."""
    return update_tune(sub, tune_id, deletedAt=now_iso(), status="cancelled")


def append_event(
    sub: str, tune_id: str, *, message: str, kind: str = "info", **extra: Any
) -> None:
    """One stage-timeline entry (bounded; the UI reads the newest 50)."""
    timestamp = now_iso()
    seq = uuid4().hex[:6]
    item = {
        "pk": user_pk(sub),
        "sk": f"{tune_sk(tune_id)}#{tune_event_sk(timestamp, seq)}",
        "entity": "tune-event",
        "tuneId": tune_id,
        "kind": kind,
        "message": message,
        "createdAt": timestamp,
        **extra,
    }
    table().put_item(Item=item)


def list_events(sub: str, tune_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
    response = table().query(
        KeyConditionExpression="pk = :pk AND begins_with(sk, :prefix)",
        ExpressionAttributeValues={
            ":pk": user_pk(sub),
            ":prefix": f"{tune_sk(tune_id)}#",
        },
        ScanIndexForward=False,
        Limit=limit,
    )
    return response.get("Items") or []


def count_active_adapters(sub: str) -> int:
    return sum(
        1 for item in list_tunes(sub, limit=200) if item.get("status") == "ready"
    )


# ---------------------------------------------------------------------------
# Usage counters
# ---------------------------------------------------------------------------
# Month/day-scoped items with a TTL, rather than counters on the quota item:
# the window resets by ceasing to exist, so there is no rollover branch to get
# wrong, and each counter is a single atomic ``ADD``.
#
#   USER#<userId> / TUNEUSAGE#M#<YYYY-MM>   trainings, warmMinutes, tunedTokens
#   USER#<userId> / TUNEUSAGE#D#<YYYY-MM-DD> requests


def _usage_sk(period: str, stamp: str) -> str:
    return f"TUNEUSAGE#{period}#{stamp}"


def _today() -> tuple[str, str]:
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc)
    return now.strftime("%Y-%m"), now.strftime("%Y-%m-%d")


def get_usage(sub: str) -> dict[str, Any]:
    """This user's fine-tuning usage for the current month and day."""
    month, day = _today()
    month_item = (
        table()
        .get_item(Key={"pk": user_pk(sub), "sk": _usage_sk("M", month)})
        .get("Item")
        or {}
    )
    day_item = (
        table()
        .get_item(Key={"pk": user_pk(sub), "sk": _usage_sk("D", day)})
        .get("Item")
        or {}
    )
    return {
        "month": month,
        "day": day,
        "trainingsThisMonth": int(month_item.get("trainings") or 0),
        "warmMinutesThisMonth": int(month_item.get("warmMinutes") or 0),
        "tunedTokensThisMonth": int(month_item.get("tunedTokens") or 0),
        "requestsToday": int(day_item.get("requests") or 0),
    }


def bump_usage(
    sub: str,
    *,
    trainings: int = 0,
    warm_minutes: int = 0,
    tuned_tokens: int = 0,
    requests: int = 0,
) -> None:
    """Atomically accrue usage. Never raises: a counter must not fail a request."""
    from datetime import datetime, timedelta, timezone

    month, day = _today()
    ttl = int((datetime.now(timezone.utc) + timedelta(days=70)).timestamp())
    monthly = {
        "trainings": int(trainings),
        "warmMinutes": int(warm_minutes),
        "tunedTokens": int(tuned_tokens),
    }
    monthly = {key: value for key, value in monthly.items() if value}
    if monthly:
        names = {f"#c{i}": key for i, key in enumerate(monthly)}
        values: dict[str, Any] = {f":v{i}": value for i, value in enumerate(monthly.values())}
        additions = ", ".join(f"#c{i} :v{i}" for i in range(len(monthly)))
        try:
            table().update_item(
                Key={"pk": user_pk(sub), "sk": _usage_sk("M", month)},
                # DynamoDB requires SET before ADD.
                UpdateExpression=f"SET expiresAt = :ttl ADD {additions}",
                ExpressionAttributeNames=names,
                ExpressionAttributeValues={**values, ":ttl": ttl},
            )
        except Exception:  # noqa: BLE001 - usage accounting is best-effort
            pass
    if requests:
        try:
            table().update_item(
                Key={"pk": user_pk(sub), "sk": _usage_sk("D", day)},
                UpdateExpression="SET expiresAt = :ttl ADD requests :r",
                ExpressionAttributeValues={":r": int(requests), ":ttl": ttl},
            )
        except Exception:  # noqa: BLE001
            pass


# ---------------------------------------------------------------------------
# Per-user limits (stored on the quota item; None clears an override)
# ---------------------------------------------------------------------------


def get_user_overrides(sub: str) -> dict[str, Any]:
    from core import tuning as tuning_core

    item = table().get_item(Key={"pk": user_pk(sub), "sk": QUOTA_SK}).get("Item") or {}
    return {
        key: item[key] for key in tuning_core.DEFAULT_LIMITS if item.get(key) is not None
    }


def set_user_limits(
    sub: str, values: dict[str, int | None], *, updated_by: str = ""
) -> dict[str, Any]:
    """Admin action: set/clear one user's fine-tuning limits.

    ``None`` removes the attribute so the user falls back to the platform
    default — this is the lever for an individual account, and it takes effect
    on the next request because limits are resolved per request.
    """
    sets: list[str] = []
    removes: list[str] = []
    values_expr: dict[str, Any] = {}
    names: dict[str, str] = {}
    for index, (key, value) in enumerate(values.items()):
        name = f"#l{index}"
        names[name] = key
        if value is None:
            removes.append(name)
            continue
        sets.append(f"{name} = :v{index}")
        values_expr[f":v{index}"] = int(value)

    if not sets and not removes:
        return {"ok": True, "changed": 0}

    # One SET section (DynamoDB allows it only once), then REMOVE. The audit
    # stamp rides in the same SET clause.
    values_expr[":ts"] = now_iso()
    values_expr[":by"] = str(updated_by or "")
    sets.extend(["tuneLimitsUpdatedAt = :ts", "tuneLimitsUpdatedBy = :by"])
    expression = "SET " + ", ".join(sets)
    if removes:
        expression += " REMOVE " + ", ".join(removes)

    table().update_item(
        Key={"pk": user_pk(sub), "sk": QUOTA_SK},
        UpdateExpression=expression,
        ExpressionAttributeValues=values_expr,
        ExpressionAttributeNames=names,
    )
    return {"ok": True, "changed": len(values)}


# ---------------------------------------------------------------------------
# Platform defaults (admin, every user)
# ---------------------------------------------------------------------------


def get_platform_limits(*, fresh: bool = False) -> dict[str, Any]:
    """Platform-wide fine-tuning defaults, cached briefly (read per request)."""
    now = time.monotonic()
    cached = _PLATFORM_CACHE.get("limits")
    if not fresh and cached is not None and now - float(_PLATFORM_CACHE["at"]) < _PLATFORM_TTL_SECONDS:
        return dict(cached)
    item = (
        table()
        .get_item(Key={"pk": TUNING_PLATFORM_PK, "sk": TUNING_PLATFORM_SK})
        .get("Item")
        or {}
    )
    from core import tuning as tuning_core

    limits = {
        key: int(item[key])
        for key in (*tuning_core.DEFAULT_LIMITS, tuning_core.PLATFORM_CONCURRENCY_KEY)
        if item.get(key) is not None
    }
    _PLATFORM_CACHE.update({"at": now, "limits": limits})
    return dict(limits)


def get_platform_limits_item() -> dict[str, Any]:
    """The raw platform-limit item (fresh), for the admin console's audit line."""
    item = (
        table()
        .get_item(Key={"pk": TUNING_PLATFORM_PK, "sk": TUNING_PLATFORM_SK})
        .get("Item")
        or {}
    )
    return {
        "values": {
            key: item[key]
            for key in item
            if key not in {"pk", "sk", "entity", "updatedAt", "updatedBy"}
        },
        "updatedAt": item.get("updatedAt"),
        "updatedBy": item.get("updatedBy"),
    }


def set_platform_limits(values: dict[str, int], *, updated_by: str = "") -> dict[str, Any]:
    """Admin action: change the default every user without an override receives."""
    if not values:
        return {"ok": True, "changed": 0}
    names: dict[str, str] = {f"#p{i}": key for i, key in enumerate(values)}
    placeholders: dict[str, Any] = {f":p{i}": int(v) for i, v in enumerate(values.values())}
    sets = ", ".join(f"{name} = :p{i}" for i, name in enumerate(names))
    table().update_item(
        Key={"pk": TUNING_PLATFORM_PK, "sk": TUNING_PLATFORM_SK},
        UpdateExpression=f"SET {sets}, updatedAt = :ts, updatedBy = :by",
        ExpressionAttributeNames=names,
        ExpressionAttributeValues={
            **placeholders,
            ":ts": now_iso(),
            ":by": str(updated_by or ""),
        },
    )
    _PLATFORM_CACHE.update({"at": 0.0, "limits": None})
    return {"ok": True, "changed": len(values)}


def reset_platform_limits(*, updated_by: str = "") -> dict[str, Any]:
    """Admin action: drop every platform override (back to code defaults)."""
    from core import tuning as tuning_core

    names = {f"#r{i}": key for i, key in enumerate(tuning_core.DEFAULT_LIMITS)}
    remove = ", ".join(names)
    table().update_item(
        Key={"pk": TUNING_PLATFORM_PK, "sk": TUNING_PLATFORM_SK},
        UpdateExpression=f"REMOVE {remove} SET updatedAt = :ts, updatedBy = :by",
        ExpressionAttributeNames=names,
        ExpressionAttributeValues={":ts": now_iso(), ":by": str(updated_by or "")},
    )
    _PLATFORM_CACHE.update({"at": 0.0, "limits": None})
    return {"ok": True}


def effective_limits(sub: str) -> dict[str, Any]:
    """What is actually in force for one user, with the override flags."""
    from core import tuning as tuning_core

    platform = get_platform_limits()
    override = get_user_overrides(sub)
    return tuning_core.merge_limits(platform, override)


# ---------------------------------------------------------------------------
# Warm state (per family)
# ---------------------------------------------------------------------------


def get_warm(family: str) -> dict[str, Any]:
    """Warmth for one family. A missing item means cold."""
    item = (
        table()
        .get_item(
            Key={"pk": TUNING_PLATFORM_PK, "sk": tuning_family_sk(family)}
        )
        .get("Item")
        or {}
    )
    warm_until = item.get("warmUntil") or ""
    from data.client import now_iso as _now

    return {
        "family": family,
        "warm": bool(item.get("warm")) and (not warm_until or warm_until > _now()),
        "copies": int(item.get("copies") or 0),
        "warmUntil": warm_until or None,
        "sessionStartedAt": item.get("sessionStartedAt"),
        "lastRequestAt": item.get("lastRequestAt"),
        "warmMinutesMonth": int(item.get("warmMinutesMonth") or 0),
    }


def list_warm() -> list[dict[str, Any]]:
    response = table().query(
        KeyConditionExpression="pk = :pk AND begins_with(sk, :prefix)",
        ExpressionAttributeValues={
            ":pk": TUNING_PLATFORM_PK,
            ":prefix": TUNING_FAMILY_PREFIX,
        },
    )
    out = []
    for item in response.get("Items") or []:
        family = str(item.get("sk") or "").replace(TUNING_FAMILY_PREFIX, "")
        out.append(get_warm(family))
    return out


def warm_up(
    family: str,
    *,
    minutes: int,
    session_cap: int,
    user_id: str,
) -> dict[str, Any]:
    """Mark a family warm and extend the session.

    The actual compute change is ``DesiredCopyCount = 1`` on the base inference
    component (``tuning_engine``); this item is the state every read uses, so a
    picker never talks to SageMaker.

    A warm-up that starts a new session bills the requested minutes; a request
    on an already-warm family only bills the extension it actually adds.
    """
    from datetime import datetime, timedelta, timezone

    now = datetime.now(timezone.utc)
    current = get_warm(family)
    previous_until = _parse_ts(current.get("warmUntil"))
    started = _parse_ts(current.get("sessionStartedAt"))

    fresh_session = not current.get("warm") or started is None
    if not fresh_session and (now - started).total_seconds() > session_cap * 60:
        fresh_session = True  # hard cap: a new session, and a new billed window

    session_started = now if fresh_session else started
    cap_until = session_started + timedelta(minutes=session_cap)
    # Warming an already-warm family extends it from the end of the current
    # window, not from "now" — otherwise a repeat click would bill nothing and
    # silently do nothing.
    base = now if fresh_session else max(now, previous_until or now)
    warm_until = min(base + timedelta(minutes=max(1, minutes)), cap_until)
    billed_from = now if fresh_session else (previous_until or now)
    billed = max(0, int((warm_until - billed_from).total_seconds() // 60))
    if fresh_session:
        billed = max(1, min(billed, minutes))

    table().update_item(
        Key={"pk": TUNING_PLATFORM_PK, "sk": tuning_family_sk(family)},
        UpdateExpression=(
            "SET entity = :entity, #fam = :family, warm = :warm, copies = :copies, "
            "warmUntil = :until, sessionStartedAt = :started, lastRequestAt = :now, "
            "warmOwnerUserId = :owner, updatedAt = :now "
            "ADD warmMinutesMonth :billed"
        ),
        # `family` is a DynamoDB reserved keyword.
        ExpressionAttributeNames={"#fam": "family"},
        ExpressionAttributeValues={
            ":entity": "tuning-warm",
            ":family": family,
            ":warm": True,
            ":copies": 1,
            ":until": warm_until.isoformat(),
            ":started": session_started.isoformat(),
            ":now": now.isoformat(),
            ":owner": user_id,
            ":billed": billed,
        },
    )
    return get_warm(family)


def _parse_ts(value: Any):
    from datetime import datetime, timezone

    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def touch_warm(family: str, *, extend_minutes: int, session_cap: int) -> dict[str, Any]:
    """Extend an already-warm family by one request (sliding window)."""
    current = get_warm(family)
    if not current.get("warm"):
        return current
    return warm_up(
        family,
        minutes=extend_minutes,
        session_cap=session_cap,
        user_id=str(current.get("warmOwnerUserId") or ""),
    )


def cool(family: str) -> dict[str, Any]:
    """Set a family cold immediately (the reconcile job does this on expiry)."""
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc).isoformat()
    table().update_item(
        Key={"pk": TUNING_PLATFORM_PK, "sk": tuning_family_sk(family)},
        UpdateExpression="SET warm = :f, copies = :z, cooledAt = :t, updatedAt = :t",
        ExpressionAttributeValues={":f": False, ":z": 0, ":t": now},
    )
    return get_warm(family)
