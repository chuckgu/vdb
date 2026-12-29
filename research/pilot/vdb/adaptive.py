"""Online drift detection. Only completed accesses enter the bounded sample."""
from collections import OrderedDict, deque
from threading import Lock
from time import perf_counter_ns as now

from .model import DBError
from .placement import compile_placement
from .migration import pressure
from .payback import Payback
from .confidence import Confidence


class Adaptive:
    def __init__(self, window, timing="eager"):
        self.timing = timing
        policy = {"eager": None, "payback": Payback, "confidence": Confidence}[timing]
        self.policy = policy(window) if policy else None
        self.window = window
        self.confirm_windows = 2
        self.chunk = min(512, max(1, window//8))
        self.lock = Lock()
        self.recent = OrderedDict()
        self.chunk_sizes = {}
        self.events = deque(maxlen=64)
        self.windows = deque(maxlen=64)
        self.epoch = self.seen = self.checks = self.plans = self.failures = 0
        self.overloaded = self.cooldown = 0
        self.planning = False
        self._reset()

    def _reset(self):
        self.n = self.cross = self.blocked = self.locks = self.wait = 0

    def _sample(self, agent, tasks, begin, end, cross, blocked, locks, active, wait_ns):
        self.n += end-begin
        self.cross += cross
        self.blocked += blocked
        self.locks += locks
        self.wait += wait_ns
        if agent not in self.recent:
            if len(self.recent) >= 64:
                key,_ = self.recent.popitem(last=False)
                self.chunk_sizes.pop(key,None)
            self.recent[agent] = (self.seen, deque(maxlen=128))
        last, tail = self.recent[agent]
        if self.seen - last > self.window*4:
            tail.clear()
        tail.extend(tasks[max(begin, end-128):end])
        self.recent[agent] = (self.seen, tail)
        self.recent.move_to_end(agent)
        if self.timing=="confidence":
            self.chunk_sizes[agent] = end-begin
        if self.n < self.window:
            return None
        self.checks += 1
        # A high cut or lock pressure is a signal to *evaluate* the current
        # layout. It is never permission to switch to a worse placement.
        bad = self.cross*4 >= self.n or self.blocked*100 >= max(1, self.locks)*6
        self.windows.append(dict(seen=self.seen, epoch=self.epoch, requests=self.n,
                                 cross=self.cross, blocked=self.blocked, locks=self.locks, wait_ns=self.wait, high=bad))
        if self.policy:
            t = now()
            self.policy.window_closed(self.windows[-1], self.recent, self.chunk_sizes)
            self.policy.controller_ns += now()-t
        window_start = self.seen-self.n
        self._reset()
        if self.cooldown:
            self.cooldown -= 1
            if self.policy and not bad:
                self.overloaded = 0
            return None
        if bad and not self.overloaded:
            self.onset = window_start
        self.overloaded = self.overloaded+1 if bad else 0
        if self.overloaded < self.confirm_windows:
            return None
        # Fast agents can otherwise dictate a new layout before a slower
        # peer has finished even one block under the changed workload.
        live = [t for t, _ in self.recent.values() if self.seen-t <= 4*self.window]
        fresh = [q for t, q in self.recent.values() if t > self.onset and self.seen-t <= 4*self.window]
        if len(fresh) < max(len(live), min(active, 64)) and self.overloaded < 5:
            return None
        self.overloaded = 0
        return fresh

    def observe(self, store, agent, tasks, begin, end, epoch, cross, blocked, locks, wait_ns=0):
        with self.lock:
            self.seen += end-begin
            if epoch != self.epoch or self.planning:
                return
            sample = self._sample(agent, tasks, begin, end, cross, blocked, locks, store.active, wait_ns)
            if sample is None:
                return
            forecast = None
            if self.policy:
                t = now()
                forecast = self.policy.evaluate(list(self.windows)[-2:],len(sample),
                                                slots=store.layout["slots"])
                self.policy.controller_ns += now()-t
                if forecast["action"] != "plan":
                    self.cooldown = forecast["retry_windows"]-1
                    self.overloaded = 1
                    return
            sample = [[(src, dst) for _, src, dst, _ in q] for q in sample]
            self.planning = True
            self.plans += 1
            event = dict(detected_after=self.seen, old_epoch=self.epoch, agents=len(sample), active_submissions=store.active)
        # The submitting worker plans, while peers continue committing.
        # Its active Python submission pins the native handle even during close.
        started = now()
        try:
            if forecast is not None:
                event["forecast"] = forecast
            plan = compile_placement(store.tx, store.index, store.partitions, sample, store.limit,
                                     incumbent=dict(store.layout["slots"]), min_gain=0.10)
            old = plan["scores"]["current"]["check"]
            new = plan["scores"][plan["candidate"]]["check"]
            event.update(algorithm=plan["algorithm"], reason=plan["reason"], samples=plan["samples"],
                         before_cost=old["cost"], candidate_cost=new["cost"], plan_ns=now()-started)
            if self.policy:
                self.policy.planned(event["plan_ns"], old["cross"], new["cross"], plan["moved"])
            if plan["moved"]:
                if store.migration == "auto":
                    windows = list(self.windows)[-2:]
                    current = dict(store.layout["slots"])
                    plan["_load"] = pressure(current, sample,
                                             sum(w["blocked"] for w in windows),
                                             sum(w["locks"] for w in windows),
                                             sum(w["wait_ns"] for w in windows), store.active-1)
                publication = now()
                if self.policy:
                    gain = (old["cross"]-new["cross"])/max(1,old["requests"])
                    def approve(decision):
                        return self.policy.approve(forecast, decision, gain,
                                                   self.seen-event["detected_after"])
                    move = store.relocate(plan, self.epoch, approve=approve)
                else:
                    move = store.relocate(plan, self.epoch)
                duration = now()-publication
                # A completed move needs no changes to Python's immutable key
                # index or to any already packed input. Only the plan changes.
                if "generation" in move:
                    store.layout = plan
                    event.update(move)
                    event["publication_ns"] = duration
                    if self.policy:
                        self.policy.published(event, current, dict(plan["slots"]), gain)
                else:
                    event.update(move,quote_ns=duration)
        except (DBError, MemoryError, OverflowError) as exc:
            # A rejected candidate must not turn a committed transfer into a retry.
            event.update(reason="aborted", error=str(exc))
        finally:
            with self.lock:
                if event.get("reason") in ("aborted", "partial"):
                    self.failures += 1
                    if self.timing=="confidence":
                        self.policy.cancel(event["detected_after"])
                self.epoch = event.get("generation", self.epoch)
                self.cooldown = 2 if "generation" in event or event.get("reason")=="deferred" else 8
                self.recent.clear()
                self.chunk_sizes.clear()
                self._reset()
                event.update(finished_after=self.seen, total_ns=now()-started)
                self.events.append(event)
                self.planning = False

    def report(self):
        # Only called by serialized explain after active submissions have drained.
        extra = {"payback":self.policy.report()} if self.policy else {}
        return dict(**extra, timing=self.timing,
                    epoch=self.epoch, seen=self.seen, checks=self.checks, plans=self.plans,
                    failures=self.failures, window=self.window, chunk=self.chunk,
                    events=list(self.events), windows=list(self.windows))
