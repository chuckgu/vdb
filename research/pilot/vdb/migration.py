"""Compile a partition-local migration rule, then specialize it to live ownership."""
from collections import Counter, defaultdict
from time import perf_counter_ns

import z3

from .model import need


def certify(prove, facts, ids, balances, step, amount):
    """Pointwise equivalence over an arbitrary physical cell and directory key.

    The storage contract assigns each slot to exactly one partition. The old
    cell is retired, the new cell must be vacant. The executor checks those
    premises and pins both owners before it can use this rule.
    """
    start = perf_counter_ns()
    k, j, q, probe = z3.Ints("move.k move.j move.key move.probe")
    a, b, c, d = z3.Ints("move.from move.to move.other_from move.other_to")
    x, y, u, v = z3.Ints("move.old move.new move.other_old move.other_new")
    ps, pd, s, t = z3.Ints("move.ps move.pd move.src move.dst")
    value, held, other, prior, location, rest = z3.Ints(
        "move.value move.floor move.other move.prior move.location move.rest")

    def separate(left, right):
        return [p != r for p in left for r in right]

    def memory(cells):
        return [z3.Implies(p != r, i != h)
                for p, i in cells for r, h in cells]

    def write(old, slot, data):
        return z3.If(probe == slot, data, old)

    def copy(old, src, dst, data):
        return write(write(old, src, 0), dst, data)

    def redirect(old, key, dest):
        return z3.If(q == key, dest, old)

    base = [a != b, value >= held, held >= 0, rest >= 0]
    here = [(a, x), (b, y)]
    after = copy(prior, x, y, value)
    kept = copy(prior, x, y, held)
    # Probe the destination, the retired slot and an arbitrary untouched cell.
    new = z3.substitute(after, (probe, y))
    new_floor = z3.substitute(kept, (probe, y))
    invariant = prove(base + memory(here), z3.Or(
        new + rest != value + rest, new < new_floor, new_floor != held,
        z3.substitute(after, (probe, x)) != 0,
        z3.And(probe != x, probe != y, after != prior),
        z3.And(q != k, redirect(location, k, y) != location),
        z3.substitute(redirect(location, k, y), (q, k)) != y), {})

    # Instantiate the actual transfer guard/effects, including rejection.
    tx = facts(2) + base + memory(here + [(ps, s), (pd, t)]) + separate((a, b), (ps, pd))
    tx += [z3.Implies(k == ids[0], x == s), z3.Implies(k == ids[1], x == t)]
    result, out = step(balances, (0, 1), amount)
    reads = [z3.substitute(after, (probe, slot), (prior, bal))
             for slot, bal in zip((s, t), balances)]
    decision, moved_out = step(reads, (0, 1), amount)
    left = write(write(after, s, moved_out[0]), t, moved_out[1])
    right = copy(write(write(prior, s, out[0]), t, out[1]), x, y, value)
    transfer = prove(tx, z3.Or(k == ids[0], k == ids[1], decision != result,
                              left != right, *[i != h for i, h in zip(moved_out, out)]), {})
    # Two moves may be reordered only if their entire lock sets are disjoint.
    pair = base + [c != d, z3.Implies(k == j, x == u)] + separate((a, b), (c, d))
    pair += memory(here + [(c, u), (d, v)])
    ab = copy(after, u, v, other)
    ba = copy(copy(prior, u, v, other), x, y, value)
    dirs = redirect(redirect(location, k, y), j, v) != redirect(redirect(location, j, v), k, y)
    moves = prove(pair, z3.Or(k == j, ab != ba, dirs), {})
    # Negative control: an unprotected old copy can resurrect a debit.
    stale = prove(facts(2) + [result == -1], balances[0] != out[0],
                  {"copied": balances[0], "live": out[0], "amount": amount})
    ok = all(p["status"] == "proved" for p in (invariant, transfer, moves))
    return dict(status="proved" if ok else "unproved", preserves=invariant,
                disjoint_transfer=transfer, disjoint_move=moves, stale_copy=stale,
                compile_ns=perf_counter_ns()-start)


def certified(tx):
    certificate = tx.parallel["migration"]
    return (tx.permissions["independent"] and tx.parallel["native_rule"]["status"] == "proved"
            and certificate["status"] == "proved" and all(
                certificate[field]["status"] == "proved"
                for field in ("preserves","disjoint_transfer","disjoint_move")))


def schedule(tx, current, slots, partitions, limit):
    """Instantiate the certificate without solving again. Emit bounded steps.

    A wave is a matching on the partition graph. Within a wave step order
    cannot affect the layout. Each edge pins exactly two partitions.
    """
    need(certified(tx),
         "Uncertified local migration", "unproved")
    need(type(limit) is int and 1 <= limit <= 4096, "Invalid step size")
    target = dict(slots)
    need(len(slots) == len(target) and target.keys() == current.keys()
         and all(type(k) is int and type(p) is int and 0 <= p < partitions for k, p in slots),
         "Incomplete or invalid destination directory", "migration")
    cap = (len(current)+partitions-1)//partitions
    need(max(Counter(target.values()).values(), default=0) <= cap, "Overfull destination", "migration")
    edges = defaultdict(list)
    for key, dst in slots:
        src = current[key]
        if src != dst:
            edges[src, dst].append(key)
    # Greedy edge coloring. A bit is set iff that owner already participates.
    busy = defaultdict(int)
    result = []
    for (a, b), keys in sorted(edges.items()):
        for i in range(0, len(keys), limit):
            mask = busy[a] | busy[b]
            free = (mask+1) & ~mask
            busy[a] |= free
            busy[b] |= free
            result.append((free.bit_length()-1, a, b, keys[i:i+limit]))
    return sorted(result)


def pressure(current, streams, blocked, locks, wait_ns, active):
    """Summarize completed traffic only. A two-bank access counts once per pair."""
    touches = Counter()
    both = Counter()
    count = 0
    for stream in streams:
        for src, dst in stream:
            a, b = current[src], current[dst]
            count += 1
            touches[a] += 1
            if a != b:
                touches[b] += 1
                both[min(a,b), max(a,b)] += 1
    return dict(requests=count, touches=touches, both=both, active=active,
                blocked_rate=blocked/max(1, locks), wait_ns=wait_ns/max(1, locks))


def choose(rows, steps, workers, load):
    """Estimate publication time plus lost service per client, in nanoseconds.

    Coefficients are fixed engineering priors, not measurements of the candidate
    executions. Try the same static lane assignment as the native dispatcher.
    """
    need(steps and 1 <= workers <= 8, "Expected a nonempty certified schedule")
    active = max(0, load["active"])
    wait = min(20000, load["wait_ns"])
    rate = load["blocked_rate"]
    waves = defaultdict(list)
    pairs = defaultdict(list)
    service = 0
    moved = 0
    for w, a, b, keys in steps:
        volume = len(keys)
        moved += volume
        hits = load["touches"][a]+load["touches"][b]-load["both"][min(a,b),max(a,b)]
        hot = hits/max(1,load["requests"])
        copy = 1200 + 80*volume
        # More active clients on these two partitions lengthen the lock queue.
        queue = hot*active*(wait + 2500*rate)
        waves[w].append(copy+queue)
        pairs[w].append((min(a,b),max(a,b)))
        service += hot*copy*min(1,active)
    # The dispatcher synchronizes only when a matching changes. Accumulate
    # lane lengths through runs of identical partition pairs.
    runs, previous = [], None
    for w, costs in waves.items():
        if pairs[w] != previous:
            runs.append(costs[:])
        else:
            for i,cost in enumerate(costs):
                runs[-1][i] += cost
        previous = pairs[w]
    width = max(map(len, waves.values()))
    scores = {}

    def score(mode, lanes, elapsed, lost):
        return dict(strategy=mode, workers=lanes, publication_ns=round(elapsed),
                    service_loss_ns=round(lost), cost_ns=round(elapsed+lost))

    # A full copy drains the live chunks, then changes every row and route.
    pause = 20*rows + min(400000, active*(wait+1000*rate)*32)
    scores["global"] = score("global", 1, 4000+40*rows+pause, pause*min(1,active))
    serial = sum(sum(costs) for costs in waves.values())
    scores["staged"] = score("staged", 1, serial, service)
    for lanes in range(2, min(workers, width)+1):
        critical = sum(max(sum(costs[i::lanes]) for i in range(lanes))
                       for costs in runs)
        team = 65000*(lanes-1)+12000*len(runs)
        candidate = score("parallel", lanes, critical+team, service*(1+rate*(lanes-1)))
        if "parallel" not in scores or candidate["cost_ns"] < scores["parallel"]["cost_ns"]:
            scores["parallel"] = candidate
    best = min(scores.values(), key=lambda r: r["cost_ns"])
    return dict(selected=best["strategy"], workers=best["workers"], costs=scores, rows=rows,
                moved=moved, waves=len(waves), barriers=len(runs)-1, width=width, steps=len(steps),
                observed=load["requests"], active=active, blocked_rate=rate,
                mean_lock_wait_ns=load["wait_ns"])


def overlap(intervals):
    """Return peak simultaneous holds, time with >=2 holds, and union length."""
    events = sorted(event for a,b in intervals if b>a for event in ((a,1),(b,-1)))
    active = peak = previous = parallel = union = 0
    for at, delta in events:
        if active:
            union += at-previous
        if active >= 2:
            parallel += at-previous
        active += delta
        peak = max(active,peak)
        previous = at
    return peak, parallel, union
