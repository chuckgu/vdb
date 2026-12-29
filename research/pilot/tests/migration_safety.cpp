// An actual simultaneous pin test, plus interleaved whole and local moves.
// No blocking hook is present in the release build.
#include <atomic>
#include <cassert>
#include <thread>
static std::atomic<unsigned> pinned{0};
static std::atomic<bool> hold{true};
static void test_after_routing(unsigned long long) {}
static void test_after_pinning(unsigned long long i) {
    if (hold && i < 2) {
        ++pinned;
        while (hold) std::this_thread::yield();
    }
}
#define VDB_STAGE_TEST
#include "../vdb/commit.cpp"

int main() {
    constexpr u64 n = 128, p = 8;
    i64 values[n*3];
    u64 keys[n], owners[n];
    for (u64 i=0; i<n; ++i) {
        keys[i] = i;
        owners[i] = i%p;
        values[3*i] = 1000000;
        values[3*i+1] = 10+i;
        values[3*i+2] = i%p;
    }
    auto *s = vdb_new(n,p,32,1,values);
    assert(s && !vdb_enable_auto(s));
    u64 changing[] = {0,2,1,3};
    Stage steps[4]{};
    for (unsigned i=0; i<4; ++i) {
        steps[i].wave=i/2;
        steps[i].src=changing[i];
        steps[i].dst=changing[i]^1;
        steps[i].count=1;
    }
    u64 done = 0;
    assert(vdb_parallel(s,0,changing,4,steps,4,&done,0)==1);
    // Make two neighboring commands share a bank. Rejection must be prior
    // to any publication, including commands in an earlier valid wave.
    steps[3].dst=steps[2].src;
    assert(vdb_parallel(s,0,changing,4,steps,4,&done,2)==1 && !done);
    steps[3].dst=2;
    std::thread mover([&] { assert(!vdb_parallel(s,0,changing,4,steps,4,&done,2)); });
    while (pinned!=2) std::this_thread::yield();
    // Both migration threads hold different partition pairs. An unrelated
    // transfer can still finish. A second planner cannot skip the generation.
    Input other{"outside",7,4,5,10};
    Output result{};
    Stats stats{};
    assert(!vdb_apply(s,&other,&result,1,&stats,nullptr));
    assert(result.status==1 && result.revision==2);
    Move rejected{};
    assert(vdb_relocate(s,0,keys,owners,n,&rejected)==2);
    hold=false;
    mover.join();
    assert(done==4 && steps[0].worker!=steps[1].worker);
    assert(steps[0].pin_ns < steps[1].finish_ns && steps[1].pin_ns < steps[0].finish_ns);
    for (auto &m : steps) assert(m.published && m.before_lo==m.after_lo);
    assert(vdb_parallel(s,0,changing,4,steps,4,&done,2)==2 && done==0);

    std::atomic<unsigned> ready{0};
    std::thread jobs[8];
    constexpr unsigned rounds=120, batch=64;
    for (unsigned a=0; a<8; ++a) {
        jobs[a]=std::thread([&,a] {
            std::string ids[batch];
            Input tx[batch];
            Output out[batch];
            Stats st{};
            ++ready;
            while (ready<=8) std::this_thread::yield();
            for (unsigned r=0;r<rounds;++r) {
                for (unsigned j=0;j<batch;++j) {
                    ids[j]=std::to_string((a*rounds+r)*batch+j);
                    u64 k=(a+j+r)%(n-1);
                    tx[j]={ids[j].c_str(),ids[j].size(),k,j%3 ? (k+1)%(n-1) : n-1,1};
                }
                assert(!vdb_apply(s,tx,out,batch,&st,nullptr));
                for (auto &o : out) assert(o.status==1);
            }
            assert(st.committed==rounds*batch);
        });
    }
    while (ready<8) std::this_thread::yield();
    ++ready;
    u64 epoch=1;
    for (unsigned r=0;r<100;++r) {
        Move global{};
        assert(!vdb_relocate(s,epoch++,keys,owners,n,&global));
        assert(global.before_lo==global.after_lo && global.after_lo==n*1000000);
        assert(!vdb_parallel(s,epoch++,changing,4,steps,4,&done,r%3==0?1:2) && done==4);
        assert(s->generation==epoch);
    }
    for (auto &worker : jobs) worker.join();
    assert(!vdb_apply(s,&other,&result,1,&stats,nullptr));
    assert(result.status==3 && result.revision==2);
    i64 balances[n], sum=0;
    assert(vdb_snapshot(s,balances)==2+8*rounds*batch);
    for (u64 k=0; k<n; ++k) {
        assert(s->row(k).floor==10+i64(k) && balances[k]>=s->row(k).floor);
        assert(s->route[k]==(k<4 ? (k^1) : k%p));
        sum+=balances[k];
    }
    assert(sum==n*1000000);
    vdb_free(s);
}
