// In-memory commit store. The Python API only supplies typed, dense account
// indices and the precise guard certified by the transfer compiler.
#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cstdint>
#include <memory>
#include <mutex>
#include <optional>
#include <thread>
#include <type_traits>
#include <string>
#include <unordered_map>
#include <vector>

namespace {
using u64 = std::uint64_t;
using i64 = std::int64_t;
using wide = __int128;
constexpr unsigned max_group = 32, stripes = 512;

u64 tick() {
    using namespace std::chrono;
    return duration_cast<nanoseconds>(steady_clock::now().time_since_epoch()).count();
}

struct Input {
    const char *id;
    u64 length, src, dst;
    i64 amount;
};
struct Output {
    u64 status, revision;  // 1 committed, 2 insufficient funds, 3 replay, 4 ID conflict, 5 scheduled
    i64 x, y;
};
struct Stats {
    u64 start, end, groups, acquisitions, blocked, wait, holds, multi,
        merged, writes, committed, fallback, id_wait, cross_requests, cross_committed,
        first_epoch, last_epoch, gate_wait, gate_blocks, route_retries;
};
struct Stage {
    u64 wave, src, dst, count;
    u64 start_rev, revision, wait_ns, held_ns, before_lo, before_hi, after_lo, after_hi;
    u64 pin_ns, finish_ns, worker, published, client_wait_ns;
};
struct Move {
    u64 generation, revision, active, moved, drain_ns, pause_ns,
        before_lo, before_hi, after_lo, after_hi, client_wait_ns;
};
struct Span { u64 begin, end; };
struct Receipt {
    u64 src, dst;
    i64 amount;
    Output out;
};
struct alignas(64) Account { i64 balance, floor; u64 part; };
// Integral of the number of queued transfer threads over time. Sampling
// at both ends of a migration pin clips long waits to the pin interval.
// The meter lock is never held while waiting for an account or the gate.
struct WaitQueue {
    std::mutex mu;
    u64 waiting = 0, last = 0, integral = 0;
    u64 sample(int delta = 0) {
        std::lock_guard<std::mutex> lock(mu);
        auto now = tick();
        integral += (now-last)*waiting;
        waiting += delta;
        last = now;
        return integral;
    }
};
struct Waiting {
    WaitQueue &queue;
    explicit Waiting(WaitQueue &q) : queue(q) { queue.sample(1); }
    ~Waiting() { queue.sample(-1); }
};
struct alignas(64) Partition { std::mutex mu; WaitQueue queue; };
struct alignas(64) IdShard {
    std::mutex mu;
    std::unordered_map<std::string, Receipt> records;
};

struct Store {
    const u64 count;
    std::vector<Account> accounts;
    std::vector<u64> position;
    std::mutex gate, planner;
    WaitQueue admissions;
    bool hybrid = false;
    std::condition_variable cv;
    std::atomic<u64> generation{0};
    u64 active = 0;
    // Installed once, before any submissions. Only the staged engine uses
    // these reserve slots and optimistic atomic owner reads.
    std::unique_ptr<std::atomic<unsigned>[]> route;
    std::vector<std::vector<u64>> vacancies;
    std::vector<u64> sizes;
    bool switching = false;
    u64 frozen = 0, reopened = 0;
    Account &row(u64 key) { return accounts[position[key]]; }
    std::vector<Partition> parts;
    std::array<IdShard, stripes> ids;
    alignas(64) std::atomic<u64> rev;
    // Updated only after Python has drained every admitted stream.
    i64 buffer = 0;
    // Indexed by immutable logical key, independent of physical migration.
    std::vector<i64> scheduled;
    i64 obligation(u64 key) const { return scheduled.empty() ? 0 : scheduled[key]; }
    unsigned limit;
    Store(u64 n, u64 count, unsigned size, u64 r)
        : count(n), accounts(n), position(n), parts(count), rev(r), limit(size) {
        for (u64 k = 0; k < n; ++k) position[k] = k;
    }
};


// A lease pins one directory for one bounded native call, not one transaction.
// The gate mutex is never held across commit work by a transfer thread.
struct Lease {
    Store &s;
    Lease(Store &store, Stats &stats) : s(store) {
        auto start = tick();
        std::unique_lock<std::mutex> lock(s.gate, std::defer_lock);
        if (!lock.try_lock() || s.switching) {
            Waiting queued(s.admissions);
            if (!lock.owns_lock()) lock.lock();
            s.cv.wait(lock, [&] { return !s.switching; });
        }
        // Include contenders that arrived while the migrator held the mutex.
        if (start < s.reopened) {
            stats.gate_wait += tick() - std::max(start, s.frozen);
            ++stats.gate_blocks;
        }
        if (!stats.groups) stats.first_epoch = s.generation;
        stats.last_epoch = s.generation;
        ++s.active;
    }
    ~Lease() {
        std::lock_guard<std::mutex> lock(s.gate);
        if (--s.active == 0 && s.switching) s.cv.notify_all();
    }
};

template<unsigned N>
struct Locks {
    std::array<std::unique_lock<std::mutex>, N> owned;
    unsigned count = 0;
    void release() {
        while (count) owned[--count].unlock();
    }
    template<class Container>
    void take(Container &pool, unsigned *keys, unsigned n, Stats *stats) {
        if (n > 1) std::sort(keys, keys+n);
        for (unsigned i = 0; i < n; ++i) {
            if (i && keys[i-1] == keys[i]) continue;
            auto &lock = owned[count++];
            lock = std::unique_lock<std::mutex>(pool[keys[i]].mu, std::defer_lock);
            ++stats->acquisitions;
            if (!lock.try_lock()) {
                ++stats->blocked;
                auto t = tick();
                if constexpr (std::is_same_v<typename Container::value_type, Partition>) {
                    Waiting queued(pool[keys[i]].queue);
                    lock.lock();
                } else {
                    lock.lock();
                }
                stats->wait += tick()-t;
            }
        }
    }
};

// Only a common credit or a common debit can be folded. Never reorder the
// stream or pass over an intervening dependency.
unsigned prefix(const Input *in, u64 left, unsigned limit) {
    unsigned n = 1;
    bool credit = true, debit = true;
    while (n < limit && n < left) {
        credit &= in[n].dst == in->dst;
        debit &= in[n].src == in->src;
        if (!credit && !debit) break;
        ++n;
    }
    return n;
}

struct Change {
    u64 key;
    i64 initial;
    wide delta;
    i64 value() const { return static_cast<i64>(initial + delta); }
};

// Linearization: acquire the union of touched partitions in order, then
// request-ID stripes in order. No other writer can observe either leg alone.
// Revision allocation reserves a contiguous range, not a publication mutex.
template<bool local>
unsigned commit(Store &s, const Input *in, Output *out, unsigned size,
                Stats &stats, Span *trace) {
    unsigned part[2*max_group], stripe[max_group], id_order[max_group];
    std::array<std::string, max_group> names;
    for (unsigned i = 0; i < size; ++i) {
        names[i].assign(in[i].id, in[i].length);
        stripe[i] = id_order[i] = std::hash<std::string>{}(names[i]) % stripes;
        // Duplicates must see a *completed* receipt, including its revision.
        for (unsigned j = 0; j < i; ++j)
            if (stripe[i] == stripe[j] && names[i] == names[j]) { size = i; break; }
    }
    Locks<2*max_group> accounts;
    if constexpr (local) {
        unsigned observed[2*max_group];
        for (;;) {
            // Never load a physical address before locking and validating.
            for (unsigned i = 0; i < size; ++i) {
                part[2*i] = observed[2*i] = s.route[in[i].src].load();
                part[2*i+1] = observed[2*i+1] = s.route[in[i].dst].load();
            }
#ifdef VDB_STAGE_TEST
            test_after_routing(in[0].src);
#endif
            accounts.take(s.parts, part, 2*size, &stats);
            unsigned i = 0;
            for (; i < size; ++i)
                if (s.route[in[i].src].load() != observed[2*i] ||
                    s.route[in[i].dst].load() != observed[2*i+1]) break;
            if (i == size) break;
            // No receipt stripe, debit or revision has been touched yet.
            accounts.release();
            ++stats.route_retries;
        }
    } else {
        for (unsigned i = 0; i < size; ++i) {
            part[2*i] = s.row(in[i].src).part;
            part[2*i+1] = s.row(in[i].dst).part;
        }
        accounts.take(s.parts, part, 2*size, &stats);
    }
    const auto begin = tick();
    if (accounts.count > 1) ++stats.multi;
    // Combining shared debits requires funding ALL pending debits per key,
    // including non-adjacent repeats within a common-credit group.
    Change changes[2*max_group];
    unsigned count = 0;
    auto change = [&](u64 key) -> Change& {
        for (unsigned i = 0; i < count; ++i)
            if (changes[i].key == key) return changes[i];
        changes[count] = {key, s.row(key).balance, 0};
        return changes[count++];
    };
    if (size > 1) {
        for (unsigned i = 0; i < size; ++i) {
            auto &src = change(in[i].src);
            src.delta -= in[i].amount;
            if (src.initial + src.delta < wide(s.row(src.key).floor) + s.buffer + s.obligation(src.key)) {
                // Only execute the head if the group's certificate does not apply.
                ++stats.fallback;
                size = 1;
                id_order[0] = stripe[0];
                break;
            }
        }
        count = 0;
    }
    Locks<max_group> receipts;
    Stats id_stats{};
    receipts.take(s.ids, id_order, size, &id_stats);
    stats.id_wait += id_stats.wait;
    Receipt *slots[max_group];
    // All potentially throwing allocations precede changes to observable data.
    for (unsigned i = 0; i < size; ++i)
        slots[i] = &s.ids[stripe[i]].records.try_emplace(names[i], Receipt{}).first->second;

    unsigned approved = 0;
    for (unsigned i = 0; i < size; ++i) {
        const Input &op = in[i];
        const Receipt &prior = *slots[i];
        if (prior.out.status) {
            out[i] = prior.out;
            out[i].status = (prior.src == op.src && prior.dst == op.dst &&
                             prior.amount == op.amount) ? 3 : 4;
            continue;
        }
        Change &src = change(op.src);
        const wide free = wide(src.value()) - s.row(op.src).floor - s.buffer;
        if (free - s.obligation(op.src) < op.amount) {
            out[i] = {free < op.amount ? 2u : 5u, approved, 0, 0};
            continue;
        }
        Change &dst = change(op.dst);
        src.delta -= op.amount;
        dst.delta += op.amount;
        // The per-request prefix is observable even when only one physical
        // change per account is written. Bounds follow from certified guards.
        out[i] = {1, ++approved, src.value(), dst.value()};
    }
    const u64 base = approved ? s.rev.fetch_add(approved) : s.rev.load();
    for (unsigned i = 0; i < size; ++i) {
        // Count actual routed requests, including those in a merged group.
        // A fallback may have locked extra accounts, so group counts differ.
        if (s.row(in[i].src).part != s.row(in[i].dst).part) {
            ++stats.cross_requests;
            if (out[i].status == 1) ++stats.cross_committed;
        }
        if (out[i].status <= 2 || out[i].status == 5) out[i].revision += base;
        if (out[i].status == 1)
            *slots[i] = {in[i].src, in[i].dst, in[i].amount, out[i]};
        if (out[i].status == 2 || out[i].status == 5) s.ids[stripe[i]].records.erase(names[i]);
    }
    for (unsigned i = 0; i < count; ++i) {
        auto &c = changes[i];
        if (c.delta) { s.row(c.key).balance = c.value(); ++stats.writes; }
    }
    stats.committed += approved;
    if (approved > 1) stats.merged += approved-1;
    const auto end = tick();
    stats.holds += end-begin;
    if (trace) trace[stats.groups] = {begin, end};
    ++stats.groups;
    return size;
}
#include "waves.hpp"
} // namespace

extern "C" {
Store *vdb_new(u64 n, u64 count, unsigned limit, u64 rev, const i64 *values) {
    if (!count || !limit || limit > max_group) return nullptr;
    try {
        auto s = std::make_unique<Store>(n, count, limit, rev);
        for (u64 i = 0; i < n; ++i) {
            const u64 partition = u64(values[3*i+2]);
            if (partition >= count) return nullptr;
            s->accounts[i] = {values[3*i], values[3*i+1], partition};
        }
        return s.release();
    } catch (...) { return nullptr; }
}
// Physical owners at installation and during quiescent diagnostics.
void vdb_layout(Store *s, u64 *owners) {
    for (u64 i = 0; i < s->count; ++i)
        owners[i] = s->route ? s->route[i].load() : s->accounts[i].part;
}
void vdb_free(Store *s) { delete s; }
int vdb_apply(Store *s, const Input *in, Output *out, u64 n, Stats *stats, Span *trace) {
    try {
        if (!stats->groups) stats->start = tick();
        if (s->route) {
            // Only the auto store needs admission tracking for the possibility
            // of switching to a whole-image copy on a later migration.
            std::optional<Lease> admission;
            if (s->hybrid) admission.emplace(*s, *stats);
            if (!stats->groups) stats->first_epoch = s->generation.load();
            for (u64 i = 0; i < n;) {
                unsigned m = prefix(in+i, n-i, s->limit);
                i += commit<true>(*s, in+i, out+i, m, *stats, trace);
            }
            stats->last_epoch = s->generation.load();
        } else {
            Lease lease(*s, *stats);
            for (u64 i = 0; i < n;) {
                unsigned m = prefix(in+i, n-i, s->limit);
                i += commit<false>(*s, in+i, out+i, m, *stats, trace);
            }
        }
        stats->end = tick();
        return 0;
    } catch (...) { return -1; }
}

// All inputs and saved receipts use immutable logical row numbers. Only this
// directory and the physical rows move. Allocate scratch space before draining.
int vdb_relocate(Store *s, u64 expected, const u64 *keys, const u64 *owners, u64 n,
                 Move *m) {
    if ((s->route && !s->hybrid) || n != s->count) return 1;
    try {
        std::unique_lock<std::mutex> serial(s->planner, std::try_to_lock);
        if (!serial || s->generation.load() != expected) return 2;
        const u64 p = s->parts.size(), cap = (n+p-1)/p;
        std::vector<Account> image(s->hybrid ? 2*cap*p : n);
        std::vector<u64> directory(n, UINT64_MAX), sizes;
        std::vector<std::vector<u64>> vacancies;
        if (s->hybrid) {
            sizes.resize(p);
            vacancies.resize(p);
        }
        for (u64 slot = 0; slot < n; ++slot) {
            const u64 k = keys[slot], owner = owners[slot];
            if (k >= n || directory[k] != UINT64_MAX || owner >= p) return 1;
            if (s->hybrid && sizes[owner] >= cap) return 1;
            directory[k] = s->hybrid ? owner*2*cap + sizes[owner]++ : slot;
        }
        if (s->hybrid) {
            for (u64 i = 0; i < p; ++i) {
                vacancies[i].reserve(2*cap);
                for (u64 j = 2*cap; j > sizes[i]; --j)
                    vacancies[i].push_back(i*2*cap+j-1);
            }
        }
        // Once the writer announces itself, new leases wait. Existing leases
        // can always finish (the condition variable releases the mutex).
        std::unique_lock<std::mutex> lock(s->gate);
        if (s->switching || s->generation != expected) return 2;
        s->switching = true;
        struct Reopen {
            Store &s;
            ~Reopen() { s.reopened = tick(); s.switching = false; s.cv.notify_all(); }
        } reopen{*s};
        const auto start = s->frozen = tick();
        const u64 initial_wait = s->admissions.sample();
        m->active = s->active;
        s->cv.wait(lock, [&] { return s->active == 0; });
        const auto drained = tick();
        m->drain_ns = drained-start;
        m->revision = s->rev.load();
        wide before = 0, after = 0;
        for (u64 slot = 0; slot < n; ++slot) {
            const auto &old = s->row(keys[slot]);
            before += old.balance;
            m->moved += old.part != owners[slot];
            image[s->hybrid ? directory[keys[slot]] : slot] = {old.balance, old.floor, owners[slot]};
        }
        for (u64 slot = 0; slot < n; ++slot) {
            const u64 k = s->hybrid ? keys[slot] : slot;
            const auto &old = s->row(k);
            const auto &next = image[directory[k]];
            if (next.balance < 0 || next.balance < next.floor ||
                old.balance != next.balance || old.floor != next.floor ||
                next.part != owners[s->hybrid ? slot : directory[k]]) return 3;
            after += next.balance;
        }
        if (before != after || s->rev.load() != m->revision) return 3;
        m->before_lo = u64(before);
        m->before_hi = u64(before >> 64);
        m->after_lo = u64(after);
        m->after_hi = u64(after >> 64);
        // Both swaps are noexcept, invisible until the gate reopens. The
        // revision counter and request-ID shards stay in the same Store.
        s->accounts.swap(image);
        s->position.swap(directory);
        if (s->hybrid) {
            s->sizes.swap(sizes);
            s->vacancies.swap(vacancies);
            for (u64 i = 0; i < n; ++i)
                s->route[keys[i]].store(owners[i], std::memory_order_relaxed);
        }
        m->generation = ++s->generation;
        m->client_wait_ns = s->admissions.sample()-initial_wait;
        m->pause_ns = tick()-start;
        return 0;
    } catch (...) { return -1; }
}

// Only at installation. Each partition has its own contiguous arena with
// room for its old and new sets at once. No vector growth during publication.
int vdb_enable_stages(Store *s) {
    if (s->route || !s->count || s->parts.size() < 2) return 1;
    try {
        const u64 p = s->parts.size(), cap = (s->count+p-1)/p;
        auto route = std::make_unique<std::atomic<unsigned>[]>(s->count);
        std::vector<u64> sizes(p), position(s->count);
        std::vector<std::vector<u64>> free(p);
        for (u64 k = 0; k < s->count; ++k) ++sizes[s->row(k).part];
        u64 extent = 0;
        for (u64 i = 0; i < p; ++i) {
            u64 n = std::max(cap, sizes[i])+cap;
            free[i].reserve(n);
            for (u64 j = n; j; --j) free[i].push_back(extent+j-1);
            extent += n;
        }
        std::vector<Account> arena(extent);
        for (u64 k = 0; k < s->count; ++k) {
            unsigned owner = s->row(k).part;
            route[k] = owner;
            position[k] = free[owner].back();
            free[owner].pop_back();
            arena[position[k]] = s->row(k);
        }
        s->position.swap(position);
        s->accounts.swap(arena);
        s->vacancies.swap(free);
        s->sizes.swap(sizes);
        s->route = std::move(route);
        return 0;
    } catch (...) { return -1; }
}

int vdb_enable_auto(Store *s) {
    int rc = vdb_enable_stages(s);
    if (!rc) s->hybrid = true;
    return rc;
}

// A reader of this diagnostic must have drained all submissions.
void vdb_positions(Store *s, u64 *slots) {
    std::copy(s->position.begin(), s->position.end(), slots);
}

int vdb_parallel(Store *s, u64 expected, const u64 *keys, u64 n,
                 Stage *steps, u64 count, u64 *completed, unsigned workers) {
    *completed = 0;
    if (!s->route || !count || !n || n > s->count || count > n || !workers || workers > 8) return 1;
    // Serializes only planners. Transfers never acquire this mutex.
    std::unique_lock<std::mutex> planner(s->planner, std::try_to_lock);
    if (!planner || s->generation.load() != expected) return 2;
    int rc = 0;
    for (u64 i = 0; i < count; ++i) steps[i].published = 0;
    try {
        const u64 p = s->parts.size(), cap = (s->count+p-1)/p;
        std::vector<u64> final = s->sizes, wave(p, UINT64_MAX), incoming(p);
        std::vector<unsigned char> seen(s->count);
        std::vector<u64> offsets(count);
        u64 pos = 0, width = 0, in_wave = 0;
        // Reject stale or malformed schedules before the first publication.
        for (u64 i = 0; i < count; ++i) {
            auto &m = steps[i];
            if (!m.count || m.count > 4096 || m.count > n-pos ||
                m.src >= p || m.dst >= p || m.src == m.dst ||
                (i && m.wave < steps[i-1].wave) || wave[m.src] == m.wave ||
                wave[m.dst] == m.wave) return 1;
            offsets[i] = pos;
            if (i && m.wave != steps[i-1].wave) in_wave = 0;
            width = std::max(width, ++in_wave);
            wave[m.src] = wave[m.dst] = m.wave;
            final[m.src] -= m.count;
            final[m.dst] += m.count;
            incoming[m.dst] += m.count;
            for (u64 j = 0; j < m.count; ++j) {
                auto k = keys[pos++];
                if (k >= s->count || seen[k] || s->route[k].load() != m.src) return 1;
                seen[k] = 1;
            }
        }
        if (pos != n) return 1;
        for (u64 i = 0; i < p; ++i)
            if (final[i] > cap || incoming[i] > s->vacancies[i].size()) return 1;

        auto publish = [&](u64 i, unsigned lane) {
            auto &m = steps[i];
            u64 pos = offsets[i];
            m.worker = lane;
            const auto start = tick();
            auto &a = s->parts[std::min(m.src, m.dst)];
            auto &b = s->parts[std::max(m.src, m.dst)];
            std::unique_lock<std::mutex> low(a.mu);
            const u64 q1 = a.queue.sample();
            std::unique_lock<std::mutex> high(b.mu);
            const u64 q2 = b.queue.sample();
            const auto pinned = tick();
            m.wait_ns = pinned-start;
            m.pin_ns = pinned;
            m.start_rev = s->rev.load();
#ifdef VDB_STAGE_TEST
            test_after_pinning(i);
#endif
            auto &free = s->vacancies[m.dst];
            wide before = 0, after = 0;
            for (u64 j = 0; j < m.count; ++j) {
                const auto &old = s->row(keys[pos+j]);
                auto &copy = s->accounts[free[free.size()-1-j]];
                copy = {old.balance, old.floor, m.dst};
                if (old.part != m.src || old.balance != copy.balance || old.floor != copy.floor ||
                    copy.balance < copy.floor || copy.balance < 0 || copy.part != m.dst) return false;
                before += old.balance;
                after += copy.balance;
            }
            if (before != after) return false;
            m.before_lo = u64(before);
            m.before_hi = u64(before >> 64);
            m.after_lo = u64(after);
            m.after_hi = u64(after >> 64);
            // Bounded, preallocated and nonthrowing. Old and new owners are
            // pinned through the last directory write. No ID shard is moved.
            for (u64 j = 0; j < m.count; ++j) {
                const auto k = keys[pos++];
                auto old = s->position[k];
                s->position[k] = free.back();
                free.pop_back();
                s->accounts[old] = {};
                s->vacancies[m.src].push_back(old);
                s->route[k].store(m.dst);
            }
            s->sizes[m.src] -= m.count;
            s->sizes[m.dst] += m.count;
            m.revision = s->rev.load();
            m.client_wait_ns = (b.queue.sample()-q2) + (a.queue.sample()-q1);
            m.finish_ns = tick();
            m.held_ns = m.finish_ns-pinned;
            m.published = 1;
            return true;
        };
        rc = run_waves(steps, count, std::min<u64>(workers, width), publish);
    } catch (...) { rc = -1; }
    // All workers have joined. A failed wave can have a non-prefix subset
    // of committed steps. Keep every verified publication, including holes.
    for (u64 i = 0; i < count; ++i) *completed += steps[i].published;
    if (*completed) ++s->generation;
    return rc;
}

int vdb_stages(Store *s, u64 expected, const u64 *keys, u64 n,
               Stage *steps, u64 count, u64 *completed) {
    return vdb_parallel(s, expected, keys, n, steps, count, completed, 1);
}

// The Python snapshot gate has drained all submitted streams.
u64 vdb_read_keys(Store *s, const u64 *keys, u64 n, i64 *values) {
    for (u64 i = 0; i < n; ++i) values[i] = s->row(keys[i]).balance;
    return s->rev.load();
}
u64 vdb_snapshot(Store *s, i64 *values) {
    for (u64 i = 0; i < s->count; ++i) values[i] = s->row(i).balance;
    return s->rev.load();
}
void vdb_revision(Store *s, u64 revision) { s->rev.store(revision); }
void vdb_buffer(Store *s, i64 value) { s->buffer = value; }
// Like vdb_revision, called only while admission is stopped and all streams
// have drained. Check the entire patch before publishing any balance or hold.
int vdb_schedule(Store *s, u64 expected, u64 next, u64 n, const u64 *keys,
                 const i64 *before, const i64 *after, const i64 *floors) {
    if (s->rev.load() != expected || next < expected || n > s->count) return -1;
    wide net = 0;
    for (u64 i = 0; i < n; ++i) {
        auto k = keys[i];
        if (k >= s->count || (i && keys[i-1] >= k) || s->row(k).balance != before[i] ||
            after[i] < 0 || floors[i] < 0 ||
            wide(after[i]) < wide(s->row(k).floor) + s->buffer + floors[i]) return -2;
        net += wide(after[i]) - before[i];
    }
    if (net != 0) return -3;
    if (s->scheduled.empty() && n) {
        try { s->scheduled.resize(s->count); } catch (...) { return -4; }
    }
    for (u64 i = 0; i < n; ++i) {
        s->row(keys[i]).balance = after[i];
        s->scheduled[keys[i]] = floors[i];
    }
    s->rev.store(next);
    return 0;
}
}
