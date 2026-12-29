// Called only after the native preflight has validated each matching.
// One team per migration, with the planner itself occupying lane zero.
template<class Publish>
int run_waves(Stage *steps, u64 count, unsigned width, Publish publish) {
    if (width == 1) {
        for (u64 i = 0; i < count; ++i)
            if (!publish(i, 0)) return 3;
        return 0;
    }
    // If two successive matchings have the same sequence of
    // undirected partition pairs, they have identical lane assignments. Each pair
    // stays on its lane, so no cross-lane dependency requires a barrier.
    std::vector<u64> ends(count);
    std::vector<unsigned char> sync(count);
    u64 previous = 0;
    for (u64 start = 0; start < count;) {
        u64 end = start+1;
        while (end < count && steps[end].wave == steps[start].wave) ++end;
        ends[start] = end;
        if (start) {
            bool same = (end-start == start-previous);
            for (u64 j = 0; same && j < end-start; ++j) {
                auto &x = steps[previous+j], &y = steps[start+j];
                same = (x.src == y.src && x.dst == y.dst) ||
                       (x.src == y.dst && x.dst == y.src);
            }
            sync[start] = !same;
        }
        previous = start;
        start = end;
    }
    std::mutex mu;
    std::condition_variable ready;
    unsigned arrived = 0;
    u64 phase = 0;
    int status = 0;
    auto stop = [&](int error) {
        std::lock_guard<std::mutex> lock(mu);
        status = error;
        ready.notify_all();
    };
    auto rendezvous = [&] {
        std::unique_lock<std::mutex> lock(mu);
        const u64 here = phase;
        if (++arrived == width) {
            ++phase;
            arrived = 0;
            ready.notify_all();
        } else {
            ready.wait(lock, [&] { return status || phase != here; });
        }
        return !status;
    };
    auto work = [&](unsigned lane) {
        try {
            // Wait for the entire team to exist before changing any routes.
            if (!rendezvous()) return;
            for (u64 start = 0; start < count;) {
                const auto end = ends[start];
                for (u64 i = start+lane; i < end; i += width) {
                    if (!publish(i, lane)) { stop(3); return; }
                }
                // All pair locks were released before the barrier.
                if (end < count && sync[end] && !rendezvous()) return;
                start = end;
            }
        } catch (...) { stop(-1); }
    };
    std::vector<std::thread> helpers;
    helpers.reserve(width-1);
    try {
        for (unsigned i = 1; i < width; ++i) helpers.emplace_back(work, i);
        work(0);
    } catch (...) { stop(-1); }
    for (auto &t : helpers) t.join();
    return status;
}
