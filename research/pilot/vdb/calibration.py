"""Online correction of the migration compiler's fixed estimates.

One owner (the adaptive planner) predicts and settles one decision at a time.
Only scores change. The certified schedule and the legal executors are inputs.
"""
from collections import OrderedDict, deque
from statistics import median


class CostModel:
    capacity = 64
    window = 9

    def __init__(self):
        self._recent = OrderedDict()
        self.version = 0

    def report(self):
        return dict(version=self.version, contexts=len(self._recent), capacity=self.capacity,
                    samples=sum(map(len, self._recent.values())), window=self.window)

    @staticmethod
    def _key(plan, candidate):
        # Logarithmic size bands. Separate idle, low-contention and busy traffic.
        load = 0 if not plan["active"] else (1 if plan["blocked_rate"] < .025 else 2)
        return (candidate["strategy"], candidate["workers"], plan["rows"].bit_length(),
                plan["moved"].bit_length(), plan["width"], load)

    @staticmethod
    def _estimate(base, history, field):
        if not history:
            return base
        # Transport each observed residual to the current workload. Keep 1/4
        # of the prior slope within a band, where queue estimates can be noisy.
        errors = [actual[field]-prior[field] + .75*(prior[field]-base)
                  for prior, actual in history]
        # Limit the impact of a single scheduler stall. Relax the bound as
        # repeated evidence accumulates, including for near-zero estimates.
        n = len(history)
        bound = n * max(50_000, base)
        adjustment = max(-bound, min(bound, median(errors)))
        return max(0, round(base + n/(n+1)*adjustment))

    def predict(self, base):
        costs = {}
        for mode, candidate in base["costs"].items():
            history = self._recent.get(self._key(base, candidate), ())
            score = costs[mode] = dict(candidate, samples=len(history))
            if history:
                for field in ("publication_ns", "service_loss_ns"):
                    score[field] = self._estimate(candidate[field], history, field)
                score["cost_ns"] = score["publication_ns"] + score["service_loss_ns"]
        best = min(costs.values(), key=lambda score: score["cost_ns"])
        return dict(base, base_selected=base["selected"], base_costs=base["costs"], costs=costs,
                    model_version=self.version, selected=best["strategy"], workers=best["workers"])

    def observe(self, plan, actual):
        if plan["model_version"] != self.version:
            return False
        prior = plan["base_costs"][plan["selected"]]
        key = self._key(plan, prior)
        if key not in self._recent:
            self._recent[key] = deque(maxlen=self.window)
            if len(self._recent) > self.capacity:
                self._recent.popitem(last=False)
        self._recent.move_to_end(key)
        self._recent[key].append((prior.copy(), actual.copy()))
        self.version += 1
        return True


def feedback(decision, elapsed_ns, client_wait_ns, model=None):
    """Called once after complete publication, never for partial migrations.

    Score the old and new predictions against the very same action. Charge
    client waiting only for overlap with the gate or held partition locks.
    """
    if elapsed_ns <= 0 or client_wait_ns < 0:
        return None
    mode = decision["selected"]
    predicted = decision["costs"][mode]["cost_ns"]
    prior = decision.get("base_costs", decision["costs"])[mode]["cost_ns"]
    lost = round(client_wait_ns / max(1, decision["active"]))
    cost = elapsed_ns + lost
    actual = dict(publication_ns=elapsed_ns, service_loss_ns=lost, cost_ns=cost)
    learned = model.observe(decision, actual) if model is not None else False
    return dict(predicted_ns=predicted, base_ns=prior, actual=actual, client_wait_ns=client_wait_ns,
                error_ns=cost-predicted, abs_error_ns=abs(cost-predicted),
                base_abs_error_ns=abs(cost-prior), learned=learned)
