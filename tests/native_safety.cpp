// Standalone sanitizer test for the same ABI used by the Python adapter.
#include "../vdb/commit.cpp"
#include <thread>
#include <cassert>

int main() {
    constexpr int n = 64, batch = 4096;
    i64 values[n*3];
    for (int i = 0; i < n; ++i) {
        values[i*3] = 10000;
        values[i*3+1] = 100;
    }
    for (unsigned p : {1, 2, 8}) {
        for (int i = 0; i < n; ++i) values[3*i+2] = i%p;
        auto s = vdb_new(n, p, 32, 1, values);
        assert(s);
        // Force a migration to drain an existing lease, independent of timing.
        u64 keys[n], owners[n];
        for (int i = 0; i < n; ++i) {
            keys[i] = n-1-i;
            owners[i] = i%p;
        }
        Stats held{}, queued{};
        Move move{};
        std::thread mover, waiting;
        {
            Lease initial(*s, held);
            mover = std::thread([&] {
                assert(vdb_relocate(s, 0, keys, owners, n, &move) == 0);
            });
            for (;;) {
                std::unique_lock<std::mutex> lock(s->gate);
                if (s->switching) break;
                lock.unlock();
                std::this_thread::yield();
            }
            waiting = std::thread([&] {
                Input in = {"test", 4, 10, 11, 1};
                Output out{};
                assert(vdb_apply(s, &in, &out, 1, &queued, nullptr) == 0);
                assert(out.status == 1 && out.x == 9999 && out.y == 10001);
            });
            for (;;) {
                std::unique_lock<std::mutex> lock(s->admissions.mu);
                if (s->admissions.waiting) break;
                lock.unlock();
                std::this_thread::yield();
            }
        }
        mover.join();
        waiting.join();
        assert(move.active == 1 && move.generation == 1 && move.revision == 1);
        assert(move.client_wait_ns && move.client_wait_ns <= queued.gate_wait);
        assert(queued.first_epoch == 1 && queued.last_epoch == 1);
        assert(vdb_relocate(s, 0, keys, owners, n, &move) == 2);
        std::thread jobs[8];
        std::atomic<u64> published{1};
        std::atomic<unsigned> ready{0};
        for (int a = 0; a < 8; ++a) {
            jobs[a] = std::thread([&, a] {
                std::vector<std::string> ids(batch);
                std::vector<Input> inputs(batch);
                std::vector<Output> out(batch);
                std::vector<Span> spans(batch);
                Stats stats{};
                for (int k = 0; k < batch; ++k) {
                    // Include reused IDs, payload conflicts and insufficient balances.
                    ids[k] = std::to_string((k%5 == 0 ? 0 : a)*batch + k/2);
                    u64 src = (k+a)%63, dst = k%128 < 64 ? 63 : (src+1)%63;
                    inputs[k] = {ids[k].c_str(), ids[k].size(), src, dst, (k%149 ? 17 : INT64_MAX)};
                }
                ++ready;
                while (ready < 9) std::this_thread::yield();
                for (int i = 0; i < batch; i += 64)
                    assert(vdb_apply(s, inputs.data()+i, out.data()+i, 64, &stats, spans.data()) == 0);
                assert(stats.last_epoch >= stats.first_epoch && stats.groups <= batch);
                published += stats.committed;
            });
        }
        while (ready < 8) std::this_thread::yield();
        ++ready;
        for (u64 generation = 1; generation <= 100; ++generation) {
            std::rotate(keys, keys+1, keys+n);
            Move next{};
            assert(vdb_relocate(s, generation, keys, owners, n, &next) == 0);
            assert(next.before_lo == n*10000 && next.after_lo == next.before_lo);
            assert(next.generation == generation+1 && next.revision >= move.revision);
            move = next;
            std::this_thread::yield();
        }
        for (auto &j : jobs) j.join();
        i64 final[n];
        assert(vdb_snapshot(s, final) == published+1);
        const u64 sample[] = {n-1, 0, 1, n-1};
        i64 observed[4];
        assert(vdb_read_keys(s, sample, 4, observed) == published+1);
        for (int i = 0; i < 4; ++i) assert(observed[i] == final[sample[i]]);
        assert(vdb_read_keys(s, nullptr, 0, nullptr) == published+1);
        i64 total = 0;
        for (i64 v : final) {
            assert(v >= 100);
            total += v;
        }
        assert(total == n*10000);
        vdb_free(s);
    }
}
