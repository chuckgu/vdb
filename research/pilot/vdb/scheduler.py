"""Admission of compatible transfer evaluations. All methods run under the DB mutex."""
from threading import Condition


class Window:
    """One ledger. Keep sums of in-flight debits and counts of in-flight credits."""
    def __init__(self, mutex):
        self.ready = Condition(mutex)
        self.plan = None
        self.debits = {}
        self.credits = {}
        self.waiters = 0

    def choose(self, tx, src, dst, amount, row):
        if not self.debits:
            return "alone"
        p = tx.permissions
        if self.plan is not tx or not p["independent"]:
            return None
        if src in self.credits or dst in self.debits:
            return None  # one transfer spends another's incoming funds
        debit, credit = src in self.debits, dst in self.credits
        if credit and not p["credit"]:
            return None
        if debit:
            if not p["budget"] or (credit and not p["same_pair"]):
                return None
            # Pairwise affordability does not imply a whole group is affordable.
            if tx.available(row) < self.debits[src] + amount:
                return None
            return "budget_credit" if credit else "budget"
        return "credit" if credit else "independent"

    def enter(self, tx, src, dst, amount):
        self.plan = tx
        self.debits[src] = self.debits.get(src, 0) + amount
        self.credits[dst] = self.credits.get(dst, 0) + 1

    def leave(self, src, dst, amount):
        self.debits[src] -= amount
        self.credits[dst] -= 1
        if not self.debits[src]:
            del self.debits[src]
        if not self.credits[dst]:
            del self.credits[dst]
        if self.waiters:
            self.ready.notify_all()

    def wait(self):
        self.waiters += 1
        try:
            self.ready.wait()
        finally:
            self.waiters -= 1
