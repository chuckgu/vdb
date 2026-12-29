"""Learn whether the timing proposal is supported by subsequent traffic.

The learner never chooses a layout. Low support restores the eager timing
rule, leaving feasibility, candidate ranking and publication to the compiler.
"""
from collections import deque

from .payback import Payback


class Confidence(Payback):
    threshold = 2/3
    memory = 6

    def __init__(self, window):
        super().__init__(window)
        self.history = {key:deque(maxlen=self.memory) for key in ("local","other")}
        self.outcomes = deque(maxlen=64)
        self.locality = deque(maxlen=8)
        self.probes = []
        self.quote_fallbacks = 0
        self.errors = {k:deque(maxlen=9) for k in ("global","staged","parallel")}
        self.settled = self.fallbacks = self.overrides = 0

    def window_closed(self, w, recent, chunk_sizes=None):
        pairs = super().window_closed(w, recent, chunk_sizes)
        self.locality.append((w["epoch"], w["cross"]*4<w["requests"]))
        # Use the incumbent at prediction time even if the actual move
        # changed every route. Never train on the window that made the call.
        keep = []
        for probe in self.probes:
            if w["seen"]-w["requests"] < probe["at"] or not pairs:
                continue  # incomplete or mixed evidence
            if probe["first"] is None:
                probe["first"] = w["seen"]
                keep.append(probe)
                continue
            slots = probe["slots"]
            cross = sum(slots[a]!=slots[b] for a,b in pairs)
            rebound = cross*4 < len(pairs)
            self.history[probe["context"]].append(rebound)
            self.settled += 1
            self.outcomes.append(dict(at=probe["at"], first=probe["first"], resolved=w["seen"],
                                      context=probe["context"], sample=len(pairs), cross=cross,
                                      rebound=rebound, correct=probe["wait"]==rebound))
        self.probes = keep

    def evaluate(self, windows, agents, *, slots):
        d = super().evaluate(windows,agents)
        epoch = windows[-1]["epoch"]
        # An incumbent that was recently local can become useful again.
        # Separate it from an unproven layout, e.g. immediately after a move.
        key = "local" if sum(e==epoch and low for e,low in self.locality)>=2 else "other"
        history = self.history[key]
        returns = sum(history)
        wait = d["action"]!="plan"
        # Beta(1,1) smoothing of the proposal's observed success frequency.
        successes = returns if wait else len(history)-returns
        score = (1+successes)/(2+len(history))
        supported = d["cross_rate"]>=.25
        reason = ("no_cross_signal" if not supported else "cold" if not history else
                  "low_confidence" if score<self.threshold else "trusted")
        fallback = reason!="trusted"
        d.update(proposal=d["action"], proposed_retry=d["retry_windows"], confidence=score,
                 context=key, support=len(history), rebounds=returns, evidence=self.settled,
                 fallback=fallback, reason=reason)
        if supported:
            # At most two pending decisions. A copy also protects the probe
            # against a later partial publication modifying the destination.
            self.probes.append(dict(at=d["at"], context=key, wait=wait,
                                    first=None, slots=dict(slots)))
        if fallback:
            self.fallbacks += 1
            self.overrides += wait
            self.deferrals -= wait
            d.update(action="plan",retry_windows=0)
        elif wait:
            # Recheck every window. Newly contradictory traffic must be
            # allowed to revoke an earlier decision to wait.
            d["retry_windows"] = 1
        return d

    def approve(self, forecast, decision, gain, elapsed_requests):
        if forecast["fallback"]:
            # Eager timing has no economic veto after compilation.
            forecast["quote_rule"] = "eager"
            return True
        proposed = super().approve(forecast, decision, gain, elapsed_requests)
        errors = self.errors[decision["selected"]]
        bound = sorted(errors)[(3*len(errors)-1)//4] if errors else None
        gap = forecast["candidate_ns"]-forecast["candidate_savings_ns"]
        # Only a veto can disagree with eager timing. Demand a margin
        # larger than the strategy's recent 75th percentile absolute error.
        uncertain = not proposed and (len(errors)<2 or gap<=bound)
        forecast.update(quote_rule="uncertain" if uncertain else "payback",
                        quote_samples=len(errors), error_bound_ns=bound,
                        proposed_publish=proposed)
        if uncertain:
            self.vetoes -= 1
            self.quote_fallbacks += 1
            forecast["publish"] = True
        return forecast["publish"]

    def published(self, event, old, new, gain):
        super().published(event,old,new,gain)
        if event.get("reason")!="partial" and event.get("feedback"):
            self.errors[event["strategy"]].append(event["feedback"]["abs_error_ns"])

    def cancel(self, at):
        # No outcome label from an aborted / partially published attempt.
        self.probes = [p for p in self.probes if p["at"]!=at]

    def report(self):
        state = super().report()
        state["confidence"] = dict(threshold=self.threshold, memory=self.memory,
                                    fallbacks=self.fallbacks, overrides=self.overrides,
                                    quote_fallbacks=self.quote_fallbacks,
                                    cost_errors_ns={k:list(v) for k,v in self.errors.items()},
                                    settled=self.settled, pending=len(self.probes),
                                    history={k:list(v) for k,v in self.history.items()},
                                    outcomes=list(self.outcomes))
        return state
