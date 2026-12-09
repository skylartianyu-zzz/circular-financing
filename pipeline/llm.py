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
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Iterable

from .config import BATCH_DISCOUNT, COST_LOG, PRICING

_CHARGE_LOCK = threading.Lock()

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
        u = usage if isinstance(usage, dict) else usage.model_dump()
        with _CHARGE_LOCK, COST_LOG.open("a") as f:
            self.spent += cost
            self.by_stage[stage] = self.by_stage.get(stage, 0) + cost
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


def _batch_log_path():
    from .config import LEDGER_DIR
    return LEDGER_DIR / "batches.json"


def _load_batch_log() -> dict:
    p = _batch_log_path()
    return json.loads(p.read_text()) if p.exists() else {}


def _save_batch_log(log: dict):
    p = _batch_log_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(log, indent=1))


def _collect(c, batch_id: str, stage: str, jobs_by_id: dict, budget: "Budget",
             on_result, poll_s: int) -> tuple[int, int, set]:
    """Wait for a batch, then charge and hand over every result whose id is a
    pending job. Returns (done, failed, ids_seen)."""
    while c.messages.batches.retrieve(batch_id).processing_status != "ended":
        time.sleep(poll_s)
    done = failed = 0
    seen = set()
    for res in c.messages.batches.results(batch_id):
        job = jobs_by_id.get(res.custom_id)
        if job is None:
            continue
        seen.add(res.custom_id)
        if res.result.type == "succeeded":
            msg = res.result.message
            budget.charge(stage, job.params["model"], msg.usage, batch=True, custom_id=res.custom_id)
            try:
                on_result(res.custom_id, msg)
                done += 1
            except Exception as e:  # noqa: BLE001 - one bad output must not kill the batch
                print(f"    ! {res.custom_id}: could not use result: {e}")
                failed += 1
        else:
            failed += 1
            err = getattr(res.result, "error", None)
            print(f"    ! {res.custom_id}: {res.result.type} "
                  f"{getattr(getattr(err, 'error', None), 'message', '')}")
    return done, failed, seen


def run_batches(stage: str, jobs: list[BatchJob], budget: Budget,
                on_result: Callable[[str, object], None],
                chunk_size: int = 250, poll_s: int = 30) -> dict:
    """Submit jobs in budget-checked chunks; call on_result(custom_id, message)
    for each success. Returns counts. Jobs that don't fit are left undone (the
    next run picks them up, because callers only skip ids they have results for).

    Every submitted batch is recorded in data/ledger/batches.json. If a run is
    interrupted after submitting, the next run collects that batch's results
    (charging them to its budget) instead of paying for the same work twice."""
    from anthropic.types.message_create_params import MessageCreateParamsNonStreaming
    from anthropic.types.messages.batch_create_params import Request

    c = client()
    done = failed = deferred = 0
    log = _load_batch_log()
    by_id = {j.custom_id: j for j in jobs}
    for bid, entry in log.items():
        if entry.get("stage") != stage or entry.get("collected"):
            continue
        overlap = by_id.keys() & set(entry.get("ids", []))
        if not overlap:
            continue
        print(f"  [{stage}] collecting earlier batch {bid} ({len(overlap)} pending result(s))")
        d, f, seen = _collect(c, bid, stage, by_id, budget, on_result, poll_s)
        done, failed = done + d, failed + f
        for cid in seen:
            by_id.pop(cid, None)
        entry["collected"] = True
        _save_batch_log(log)
    jobs = [j for j in jobs if j.custom_id in by_id]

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
        log[batch.id] = {"stage": stage, "ids": [j.custom_id for j in chunk], "collected": False,
                         "run_id": getattr(budget, "run_id", None) or getattr(getattr(budget, "parent", None), "run_id", None)}
        _save_batch_log(log)
        d, f, _ = _collect(c, batch.id, stage, {j.custom_id: j for j in chunk}, budget, on_result, poll_s)
        done, failed = done + d, failed + f
        log[batch.id]["collected"] = True
        _save_batch_log(log)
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
