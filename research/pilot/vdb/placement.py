"""Late physical planning for an already proved two-key transfer program.

The profile can affect locality only. No profile entry can waive a runtime lock.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from itertools import zip_longest
from time import perf_counter_ns

from .model import need


def normalize(access, accounts):
    """Each stream is an agent's ordered source/destination observations."""
    need(type(access) is list, "Expected a list of access streams", "profile")
    streams = []
    for stream in access:
        need(type(stream) is list, "Expected an agent stream", "profile")
        pairs = []
        for pair in stream:
            if type(pair) is dict:
                pair = (pair.get("source"), pair.get("destination"))
            need(type(pair) in (tuple, list) and len(pair) == 2, "Expected two keys", "profile")
            a, b = pair
            need(type(a) is int and type(b) is int and a != b and a in accounts and b in accounts,
                 "Expected distinct, existing account keys", "profile")
            pairs.append((a, b))
        if pairs:
            streams.append(pairs)
    return streams


def intersections(pairs):
    """Count pairs of sets with nonempty intersection, each set of size 1 or 2."""
    singles, doubles = Counter(), Counter()
    total = 0
    for a, b in pairs:
        total += singles[a]
        singles[a] += 1
        if a != b:
            ab = (a, b) if a < b else (b, a)
            total += singles[b] - doubles[ab]
            singles[b] += 1
            doubles[ab] += 1
    return total


def group_locks(streams, owners, limit):
    """Estimate account locks after structural prefix folding, without amounts.

    A runtime rejection or replay may split the prefix. This estimate is a
    cost guard, never permission to merge or to skip a lock.
    """
    locks = 0
    for stream in streams:
        i = 0
        while i < len(stream):
            source, destination = stream[i]
            debit = credit = True
            touched = set()
            start = i
            while i < len(stream) and i-start < limit:
                a, b = stream[i]
                debit = debit and source == a
                credit = credit and destination == b
                if not (debit or credit):
                    break
                touched.update((owners[a], owners[b]))
                i += 1
            locks += len(touched)
    return locks


class Sample:
    def __init__(self, streams, limit=1):
        self.streams, self.limit = streams, limit
        self.slots = []
        self.independent = self.dependencies = self.n = 0
        # Matching ordinal positions are a proxy for concurrency. An actual
        # commit still takes all locks for the request regardless of this proxy.
        for slot in zip_longest(*streams):
            requests = [pair for pair in slot if pair is not None]
            self.slots.append(requests)
            n = len(requests)
            self.n += n
            shared = intersections(requests)
            self.dependencies += shared
            self.independent += n*(n-1)//2 - shared

    def evaluate(self, owners):
        shared = cross = 0
        loads = Counter()
        for requests in self.slots:
            routes = [(owners[a], owners[b]) for a, b in requests]
            shared += intersections(routes)
            for a, b in routes:
                loads[a] += 1
                if a != b:
                    loads[b] += 1
                    cross += 1
        # Every true shared-key pair must share a lock. The remainder are
        # logically independent pairs that would contend solely due to layout.
        avoidable = shared - self.dependencies
        peak = max(loads.values(), default=0)
        cost = (cross + peak)/max(self.n, 1) + avoidable/max(self.independent, 1)
        locks = (self.n + cross if self.limit == 1 else
                 group_locks(self.streams, owners, self.limit))
        return dict(requests=self.n, cross=cross, group_locks=locks, independent_pairs=self.independent,
                    shared_key_pairs=self.dependencies, false_conflicts=avoidable,
                    busiest=peak, cost=cost)


def graph_candidates(accounts, streams, partitions):
    """Produce bounded-size placements from weighted edges and agent affinity."""
    cap = (len(accounts)+partitions-1)//partitions
    edges, degree = Counter(), Counter()
    activity = defaultdict(Counter)
    for agent, stream in enumerate(streams):
        for a, b in stream:
            edges[min(a, b), max(a, b)] += 1
            degree[a] += 1
            degree[b] += 1
            activity[a][agent] += 1
            activity[b][agent] += 1

    def pack(groups):
        # Pack the busiest clusters first. Cold rows occupy leftover slots.
        sizes, load = [0]*partitions, [0]*partitions
        owners = {}

        def place(group):
            volume = sum(degree[k] for k in group)
            options = [p for p in range(partitions) if sizes[p] + len(group) <= cap]
            if not options:
                for key in group:
                    place([key])
                return
            p = min(options, key=lambda i: (load[i], sizes[i], i))
            sizes[p] += len(group)
            load[p] += volume
            for k in group:
                owners[k] = p

        ordered = sorted(groups, key=lambda g: (-sum(degree[k] for k in g), -len(g), g[0]))
        for group in ordered:
            place(group)
        return owners

    # Heavy-edge contraction. Never contract a component past the row budget.
    parent = {k: k for k in accounts}
    size = {k: 1 for k in accounts}

    def root(k):
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    for (a, b), _ in sorted(edges.items(), key=lambda item: (-item[1], item[0])):
        x, y = root(a), root(b)
        if x != y and size[x]+size[y] <= cap:
            if size[x] < size[y]:
                x, y = y, x
            parent[y] = x
            size[x] += size[y]
    components = defaultdict(list)
    for key in sorted(accounts):
        components[root(key)].append(key)
    yield "edges", pack(components.values())

    # Work that occurs on just one stream can share a lock. Separate streams
    # with disjoint read/write sets should not be forced onto that same lock.
    cohorts = defaultdict(list)
    for k in sorted(accounts):
        users = activity[k]
        owner = min(users, key=lambda a: (-users[a], a)) if users else -1
        cohorts[owner].append(k)
    groups = []
    for members in cohorts.values():
        members.sort(key=lambda k: (-degree[k], k))
        groups.extend(members[i:i+cap] for i in range(0, len(members), cap))
    yield "streams", pack(groups)


def compile_placement(tx, accounts, partitions, access, merge_limit=1, *, incumbent=None, min_gain=0.02):
    """Bind the two proved account access paths to one immutable key directory."""
    start = perf_counter_ns()
    streams = normalize(access, accounts)
    baseline = {k: k % partitions for k in accounts}
    reference = "modulo" if incumbent is None else "current"
    original = baseline if incumbent is None else incumbent
    chosen, algorithm = original, reference
    cap = (len(accounts)+partitions-1)//partitions
    # With enough history, reserve the last quarter for a decision about
    # generalization. Very short, explicitly declared traces are used as-is.
    holdout = bool(streams) and min(map(len, streams)) >= 16
    if holdout:
        train = [s[:-(len(s)//4)] for s in streams]
        check = [s[len(t):] for s, t in zip(streams, train)]
    else:
        train = check = streams
    fit, validation = Sample(train, merge_limit), Sample(check, merge_limit)
    plans = {reference: original}
    if incumbent is not None and max(Counter(baseline.values()).values()) <= cap:
        plans["modulo"] = baseline
    reason = "no_access" if not streams else "independence_unproved"
    if streams and tx.permissions["independent"] and partitions > 1:
        plans.update(graph_candidates(accounts, train, partitions))
        reason = "no_clear_gain"
    elif partitions == 1:
        reason = "single_partition"
    scores = {name: {"fit": fit.evaluate(mapping), "check": validation.evaluate(mapping)}
              for name, mapping in plans.items()}
    # An unseen workload is never assumed to follow the sample. Retain the old
    # mapping on ties, small gains or a regression on the validation sample.
    best = min(scores, key=lambda name: scores[name]["fit"]["cost"])
    old = scores[reference]["check"]
    new = scores[best]["check"]
    if best != reference and old["cost"]-new["cost"] >= min_gain and new["cross"] <= old["cross"]:
        if new["group_locks"] > old["group_locks"]:
            reason = "more_group_locks"
        else:
            chosen, algorithm, reason = plans[best], best, "lower_cost"

    counts = Counter(chosen.values())
    need(chosen.keys() == accounts.keys() and all(0 <= p < partitions for p in counts)
         and (algorithm == reference or max(counts.values()) <= cap),
         "Invalid physical placement", "invariant")
    # A selected plan physically packs the C++ rows into partition ranges.
    # Retain the previous insertion order on the exact legacy route.
    order = (sorted(chosen, key=lambda k: (chosen[k], k)) if algorithm != reference
             else list(original))
    report = dict(algorithm=algorithm, candidate=best, reason=reason, partitions=partitions,
                  independent=tx.permissions["independent"], samples=sum(map(len, streams)),
                  holdout=holdout, scores=scores, candidate_capacity=cap,
                  row_counts=[counts[i] for i in range(partitions)],
                  moved=sum(chosen[k] != original[k] for k in accounts),
                  packed=algorithm != reference, slots=[[k, chosen[k]] for k in order],
                  compile_ns=perf_counter_ns()-start)
    return report
