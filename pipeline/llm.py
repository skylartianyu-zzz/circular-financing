"""Claude API access with hard budget enforcement.

All LLM spend goes through `Budget`, which logs every request's real token
usage to data/ledger/cost_log.jsonl. Bulk stages use the Message Batches API
(50% price) and are submitted in chunks: before each chunk the projected cost
is checked against what is left, so a run can never overshoot its cap by more
than one chunk's estimate error.
"""
from __future__ import annotations

import json
import math
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Iterable

from .config import BATCH_DISCOUNT, COST_LOG, PRICING

WEB_SEARCH_USD = 10 / 1000   # per search request


class BudgetExceeded(RuntimeError):
    pass


def usage_cost(model: str, usage, batch: bool = False) -> float:
    p = PRICING[model]
    u = usage if isinstance(usage, dict) else usage.model_dump()
    cache_write = u.get("cache_creation_input_tokens") or 0
    cache_read = u.get("cache_read_input_tokens") or 0
    cost = ((u.get("input_tokens") or 0) * p["in"]
            + cache_write * p["in"] * 1.25
            + cache_read * p["cache_read"]
            + (u.get("output_tokens") or 0) * p["out"]) / 1e6
    if batch:
        cost *= BATCH_DISCOUNT
    searches = ((u.get("server_tool_use") or {}).get("web_search_requests") or 0)
    return cost + searches * WEB_SEARCH_USD


class Budget:
    """Tracks spend for one pipeline run against a USD cap."""

    def __init__(self, cap_usd: float, run_id: str | None = None):
        self.cap = cap_usd
        self.run_id = run_id or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
        self.spent = 0.0
        self.by_stage: dict[str, float] = {}
        COST_LOG.parent.mkdir(parents=True, exist_ok=True)

    @property
    def remaining(self) -> float:
        return self.cap - self.spent

    def charge(self, stage: str, model: str, usage, batch: bool, custom_id: str = "") -> float:
        cost = usage_cost(model, usage, batch)
        self.spent += cost
        self.by_stage[stage] = self.by_stage.get(stage, 0) + cost
        u = usage if isinstance(usage, dict) else usage.model_dump()
        with COST_LOG.open("a") as f:
            f.write(json.dumps({
                "run_id": self.run_id, "stage": stage, "model": model, "batch": batch,
                "id": custom_id, "usd": round(cost, 6),
                "in": u.get("input_tokens"), "out": u.get("output_tokens"),
                "cache_read": u.get("cache_read_input_tokens"),
                "cache_write": u.get("cache_creation_input_tokens"),
            }) + "\n")
        return cost

    def stage(self, name: str, share: float) -> "StageBudget":
        """A sub-budget capped at `share` of the run cap (and what's left)."""
        return StageBudget(self, name, self.cap * share)

    def summary(self) -> dict:
        return {"run_id": self.run_id, "cap_usd": self.cap, "spent_usd": round(self.spent, 4),
                "by_stage": {k: round(v, 4) for k, v in self.by_stage.items()}}


class StageBudget:
    """Charges the parent run budget, but stops at its own cap."""

    def __init__(self, parent: Budget, name: str, cap: float):
        self.parent, self.name, self.cap, self.spent = parent, name, cap, 0.0

    @property
    def remaining(self) -> float:
        return min(self.cap - self.spent, self.parent.remaining)

    def charge(self, stage, model, usage, batch, custom_id=""):
        cost = self.parent.charge(stage, model, usage, batch, custom_id)
        self.spent += cost
        return cost


def client():
    import anthropic

    return anthropic.Anthropic(max_retries=4)


def estimate_tokens(text: str) -> int:
    return math.ceil(len(text) / 3.6)


@dataclass
class BatchJob:
    custom_id: str
    params: dict
    est_cost: float          # projected USD at batch price


def run_batches(stage: str, jobs: list[BatchJob], budget: Budget,
                on_result: Callable[[str, object], None],
                chunk_size: int = 250, poll_s: int = 30) -> dict:
    """Submit jobs in budget-checked chunks; call on_result(custom_id, message)
    for each success. Returns counts. Jobs that don't fit are left undone (the
    next run picks them up, because callers only skip ids they have results for)."""
    from anthropic.types.message_create_params import MessageCreateParamsNonStreaming
    from anthropic.types.messages.batch_create_params import Request

    c = client()
    done = failed = deferred = 0
    i = 0
    while i < len(jobs):
        chunk = jobs[i:i + chunk_size]
        projected = sum(j.est_cost for j in chunk)
        if projected > budget.remaining:
            # shrink the chunk to what still fits
            fit, acc = [], 0.0
            for j in chunk:
                if acc + j.est_cost > budget.remaining:
                    break
                fit.append(j)
                acc += j.est_cost
            if not fit:
                deferred = len(jobs) - i
                print(f"  [{stage}] budget left ${budget.remaining:.2f}; deferring {deferred} request(s)")
                break
            chunk = fit
            projected = acc
        print(f"  [{stage}] submitting {len(chunk)} request(s), projected ${projected:.2f}, "
              f"remaining ${budget.remaining:.2f}")
        batch = c.messages.batches.create(requests=[
            Request(custom_id=j.custom_id, params=MessageCreateParamsNonStreaming(**j.params))
            for j in chunk])
        while True:
            b = c.messages.batches.retrieve(batch.id)
            if b.processing_status == "ended":
                break
            time.sleep(poll_s)
        model_by_id = {j.custom_id: j.params["model"] for j in chunk}
        for res in c.messages.batches.results(batch.id):
            if res.result.type == "succeeded":
                msg = res.result.message
                budget.charge(stage, model_by_id[res.custom_id], msg.usage, batch=True,
                              custom_id=res.custom_id)
                try:
                    on_result(res.custom_id, msg)
                    done += 1
                except Exception as e:  # noqa: BLE001 - one bad output must not kill the batch
                    print(f"    ! {res.custom_id}: could not use result: {e}")
                    failed += 1
            else:
                failed += 1
                err = getattr(res.result, "error", None)
                print(f"    ! {res.custom_id}: {res.result.type} {getattr(getattr(err, 'error', None), 'message', '')}")
        print(f"  [{stage}] chunk done; spent so far ${budget.spent:.2f}")
        i += len(chunk)
    return {"done": done, "failed": failed, "deferred": deferred}


def run_sync(stage: str, model: str, params: dict, budget: Budget, est_cost: float,
             custom_id: str = ""):
    """One synchronous request (used for web-search discovery and small jobs)."""
    if est_cost > budget.remaining:
        raise BudgetExceeded(f"{stage}: need ~${est_cost:.2f}, ${budget.remaining:.2f} left")
    c = client()
    messages = list(params.pop("messages"))
    container = None
    for _ in range(6):   # resume server-tool pause_turn a few times at most
        extra = {"container": container} if container else {}
        resp = c.messages.create(model=model, messages=messages, **params, **extra)
        budget.charge(stage, model, resp.usage, batch=False, custom_id=custom_id)
        if getattr(resp, "container", None):
            container = resp.container.id
        if resp.stop_reason != "pause_turn":
            return resp, messages + [{"role": "assistant", "content": resp.content}]
        messages = messages + [{"role": "assistant", "content": resp.content}]
    return resp, messages


def text_of(msg) -> str:
    return "".join(b.text for b in msg.content if b.type == "text")


def new_id() -> str:
    return uuid.uuid4().hex[:10]


def chunks(it: Iterable, n: int):
    buf = []
    for x in it:
        buf.append(x)
        if len(buf) == n:
            yield buf
            buf = []
    if buf:
        yield buf
