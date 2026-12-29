// Deterministic races. Hooks are absent from the production build and benchmarks.
#include <atomic>
#include <thread>
#include <cassert>
static std::atomic<bool> testing{true}, parked{false}, sampled{false}, release_step{false};
static void test_after_routing(unsigned long long src) {
    if (testing && src == 0) sampled = true;
}
static void test_after_pinning(unsigned long long i) {
    if (testing && i == 0) {
        parked = true;
        while (!release_step) std::this_thread::yield();
    }
}
#define VDB_STAGE_TEST
#include "../vdb/commit.cpp"

int main() {
    constexpr u64 n = 64;
    i64 initial[3*n];
    for (u64 k = 0; k < n; ++k) {
        initial[3*k] = 100000;
        initial[3*k+1] = 100+k;
        initial[3*k+2] = k%8;
    }
    auto *s = vdb_new(n,8,32,1,initial);
    assert(s && vdb_enable_stages(s) == 0);
    u64 keys[] = {0,1}, done = 0;
    Stage pair[2]{};
    pair[0].dst = 1;
    pair[1].src = pair[1].wave = 1;
    pair[0].count = pair[1].count = 1;
    // Wrong wave, repeated key, stale generation and overfull target.
    pair[1].wave = 0;
    assert(vdb_stages(s,0,keys,2,pair,2,&done)==1 && done==0);
    pair[1].wave = 1;
    u64 repeated[] = {0,0};
    assert(vdb_stages(s,0,repeated,2,pair,2,&done)==1 && done==0);
    assert(vdb_stages(s,1,keys,2,pair,2,&done)==2 && done==0);
    assert(vdb_stages(s,0,keys,1,pair,1,&done)==1 && done==0);
    // Freeze publication while both locks actually belong to the mover.
    std::thread mover([&] { assert(vdb_stages(s,0,keys,2,pair,2,&done)==0); });
    while (!parked) std::this_thread::yield();
    Input concurrent = {"free",4,2,3,20}, moving = {"busy",4,0,4,30};
    Stats other{}, affected{};
    Output good{}, delayed{};
    std::thread peer([&] { assert(!vdb_apply(s,&moving,&delayed,1,&affected,nullptr)); });
    while (!sampled) std::this_thread::yield();
    assert(!vdb_apply(s,&concurrent,&good,1,&other,nullptr));
    assert(good.status == 1 && good.revision == 2 && good.x==99980 && good.y==100020);
    for (;;) {
        auto &queue = s->parts[0].queue;
        std::unique_lock<std::mutex> lock(queue.mu);
        if (queue.waiting) break;
        lock.unlock();
        std::this_thread::yield();
    }
    release_step = true;
    peer.join();
    mover.join();
    testing = false;
    assert(done == 2 && pair[0].start_rev == 1 && pair[0].revision == 2);
    assert(pair[0].client_wait_ns && pair[0].client_wait_ns <= affected.wait);
    const u64 original_wait = affected.wait;
    assert(delayed.status == 1 && delayed.revision == 3 && delayed.x == 99970);
    assert(affected.route_retries == 1 && !affected.gate_blocks && !other.gate_blocks);
    assert(s->route[0]==1 && s->route[1]==0 && s->row(0).floor==100);
    // Race cross-partition and merged transfers against many changes.
    constexpr int workers=8, blocks=96, chunk=64;
    std::atomic<unsigned> ready{0};
    std::thread jobs[workers];
    std::atomic<u64> count{0}, worker_wait{0};
    u64 attributed_wait = 0;
    for (int a=0; a<workers; ++a) {
        jobs[a] = std::thread([&,a] {
            std::string ids[chunk];
            Input batch[chunk];
            Output out[chunk];
            Stats stats{};
            ++ready;
            while (ready <= workers) std::this_thread::yield();
            for (int j=0;j<blocks;++j) {
                for (int i=0;i<chunk;++i) {
                    ids[i] = std::to_string((a*blocks+j)*chunk+i);
                    u64 src = (a+i+j)%(n-1);
                    batch[i]={ids[i].c_str(),ids[i].size(),src,i%3 ? n-1 : (src+1)%(n-1),2};
                }
                assert(!vdb_apply(s,batch,out,chunk,&stats,nullptr));
                for (auto &o : out) assert(o.status==1);
            }
            count += stats.committed;
            worker_wait += stats.wait;
        });
    }
    while (ready < workers) std::this_thread::yield();
    ++ready;
    for (u64 i=1; i<=300; ++i) {
        std::swap(keys[0],keys[1]);
        assert(vdb_stages(s,i,keys,2,pair,2,&done)==0 && done==2);
        for (auto &m:pair) {
            assert(m.before_lo==m.after_lo && m.before_hi==m.after_hi);
            attributed_wait += m.client_wait_ns;
        }
    }
    for (auto &job:jobs) job.join();
    // pair is overwritten on every migration. Compare all 300 moves to
    // the workers that actually ran during them, not the earlier parked peer.
    assert(attributed_wait <= worker_wait.load());
    assert(!vdb_apply(s,&moving,&delayed,1,&affected,nullptr));
    assert(affected.wait >= original_wait);
    assert(delayed.status==3 && delayed.revision==3);
    i64 balances[n], sum=0;
    assert(vdb_snapshot(s,balances)==count+3);
    for (u64 k=0;k<n;++k) {
        assert(s->row(k).floor==100+i64(k) && balances[k]>=s->row(k).floor);
        sum+=balances[k];
    }
    assert(sum==n*100000);
    vdb_free(s);
}
