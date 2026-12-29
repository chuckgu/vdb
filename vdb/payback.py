"""Decide when to run the placement compiler and when to publish its result.

Inputs are completed windows and observed outcomes from this store only.
Time estimates use ns. A forecast is advisory and cannot authorize a move.
"""
from collections import deque
from math import ceil
from statistics import median


class Payback:
    def __init__(self, window):
        self.window = window
        self.start = 0
        self.previous = {}
        self.lifetimes = deque(maxlen=24)
        self.prices = deque(maxlen=24)
        self.plans = deque(maxlen=9)
        self.opportunities = deque(maxlen=9)
        self.moves = deque(maxlen=9)
        self.retention = deque(maxlen=9)
        self.decisions = deque(maxlen=64)
        self.pending = None
        self.controller_ns = 0
        self.evaluations = self.deferrals = self.vetoes = 0
        self.plan_samples = self.move_samples = self.followups = 0

    def window_closed(self, w, recent, chunk_sizes=None):
        # A per-agent sketch survives a change of physical locations. Bound
        # sampling work even for very large streams or an idle agent returning.
        begin = w["seen"]-w["requests"]
        pairs = []
        signatures = {}
        common = possible = 0
        for agent, (last, tail) in recent.items():
            if last <= begin:
                continue
            keys = set()
            # For confidence labels restrict even a short final batch to
            # fresh accesses. The original payback sampler uses its tail.
            size = min(24,chunk_sizes[agent]) if chunk_sizes else 24
            for _, a, b, _ in list(tail)[-size:]:
                keys.add(a)
                keys.add(b)
                pairs.append((a,b))
            signatures[agent] = keys
            if agent in self.previous:
                prev = self.previous[agent]
                possible += min(len(keys),len(prev))
                common += len(keys & prev)
        if possible and common*2 < possible and begin > self.start:
            self.lifetimes.append(begin-self.start)
            self.start = begin
        self.previous = signatures
        n = w["requests"]
        rate, wait = w["cross"]/n, w["wait_ns"]/n
        self.prices.append((rate,wait))
        # Score a published layout on new accesses using *both* directories.
        # Retain only the immediately previous directory, for up to two windows.
        if self.pending and pairs:
            p = self.pending
            def cuts(slots):
                return sum(slots[a]!=slots[b] for a,b in pairs)
            p["saved"] += cuts(p["old"])-cuts(p["new"])
            p["requests"] += len(pairs)
            p["windows"] += 1
            if p["windows"] == 2:
                ratio = p["saved"]/p["requests"]/p["forecast"]
                self.retention.append(max(0.,min(1.,ratio)))
                self.followups += 1
                self.pending = None
        return pairs

    def _price(self, current_wait, rate):
        # Estimate aggregate wait per avoidable two-partition transfer.
        # Anchor to the current signal so that a new pressure level matters.
        low = [(x,t) for x,t in self.prices if x < .25]
        high = [(x,t) for x,t in self.prices if x >= .25]
        x0 = median(x for x,_ in low) if low else 0.
        t0 = median(t for _,t in low) if low else 0.
        current = max(0., current_wait-t0)/max(.20,rate-x0)
        if high:
            typical = max(0., median(t for _,t in high)-t0)/max(.20,median(x for x,_ in high)-x0)
            current = (current+typical)/2
        return round(min(30_000, current)+150)

    def evaluate(self, windows, agents, *, slots=None):
        w = windows[-1]
        age = w["seen"]-self.start
        # Conditional residual lifetime. A persistent, previously unseen
        # regime gets an expanding horizon instead of a permanent veto.
        prior = min(32*self.window,max(age,8*self.window))
        remaining = [length-age for length in self.lifetimes if length>=age]
        horizon = round((prior+sum(remaining))/(1+len(remaining)))
        n = sum(x["requests"] for x in windows)
        rate = sum(x["cross"] for x in windows)/n
        price = self._price(sum(x["wait_ns"] for x in windows)/n, rate)
        retention = (2+sum(self.retention))/(2+len(self.retention))
        plan = round(median(self.plans)) if self.plans else 500_000 + agents*450_000
        move = round(median(self.moves)) if self.moves else 900_000
        # Count rejected placement candidates as zero addressable traffic.
        fraction = (2*.85+sum(self.opportunities))/(2+len(self.opportunities))
        per_request = price * rate * fraction * retention / max(1,agents)
        benefit = round(horizon*per_request)
        required = ceil((plan+move)/per_request) if per_request>0 else None
        if age < 3*self.window:
            reason = "confirm_pattern"
        elif benefit <= plan+move:
            reason = "wait_for_savings"
        else:
            reason = "plan"
        delay = 1
        if reason=="wait_for_savings":
            delay = 4 if required is None else max(1,min(4,ceil((required-horizon)/self.window)))
        self.evaluations += 1
        self.deferrals += reason!="plan"
        d = dict(at=w["seen"], age=age, remaining=horizon, lifetimes=len(self.lifetimes),
                 price_ns=price, fraction=fraction, retained=retention, agents=agents, cross_rate=rate,
                 plan_ns=plan, move_ns=move, savings_ns=benefit, break_even=required,
                 plan_samples=self.plan_samples, move_samples=self.move_samples,
                 followups=self.followups, action=reason,
                 retry_windows=delay if reason!="plan" else 0)
        self.decisions.append(d)
        return d

    def approve(self, forecast, decision, gain, elapsed_requests):
        # The plan is now a sunk cost. Spend only if the remaining expected
        # savings cover this candidate's calibrated publication and wait.
        residual = max(0, forecast["remaining"]-elapsed_requests)
        savings = round(residual * gain * forecast["price_ns"] * forecast["retained"]
                        / max(1,forecast["agents"]))
        candidate = decision["costs"][decision["selected"]]["cost_ns"]
        accept = savings > candidate
        self.vetoes += not accept
        forecast.update(candidate_ns=candidate, candidate_gain=gain, remaining_at_quote=residual,
                        candidate_savings_ns=savings, publish=accept)
        return accept

    def planned(self, elapsed, old_cross, new_cross, eligible):
        fraction = (old_cross-new_cross)/max(1,old_cross) if eligible else 0.
        self.opportunities.append(max(0.,min(1.,fraction)))
        self.plans.append(elapsed)
        self.plan_samples += 1

    def published(self, event, old, new, gain):
        self.pending = None
        if event.get("reason") == "partial" or not event.get("feedback"):
            return
        lost = event["feedback"]["actual"]["service_loss_ns"]
        self.moves.append(event["publication_ns"]+lost)
        self.move_samples += 1
        if gain>0:
            self.pending = dict(old=old, new=new, forecast=gain, windows=0, requests=0, saved=0)

    def report(self):
        return dict(evaluations=self.evaluations, deferrals=self.deferrals, vetoes=self.vetoes,
                    plan_samples=self.plan_samples, move_samples=self.move_samples,
                    followups=self.followups, controller_ns=self.controller_ns,
                    lifetimes=list(self.lifetimes), observed_retention=list(self.retention),
                    planning_ns=list(self.plans), moving_ns=list(self.moves),
                    opportunities=list(self.opportunities),
                    decisions=list(self.decisions))
