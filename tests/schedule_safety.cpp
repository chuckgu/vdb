// Check the ABI used by due settlement, migration and parallel debit admission.
#include "../vdb/commit.cpp"
#include <cassert>
#include <thread>

int main() {
    i64 init[] = {1000, 10, 0, 500, 20, 1, 500, 30, 0};
    auto s = vdb_new(3, 2, 32, 1, init);
    assert(s);
    vdb_buffer(s, 40);
    u64 keys[] = {0,1,2};
    i64 opening[] = {1000,500,500}, floor[] = {550,0,0};
    assert(vdb_schedule(s,1,2,3,keys,opening,opening,floor)==0);
    u64 owners[] = {1,0,1};
    Move move{};
    assert(vdb_relocate(s,0,keys,owners,3,&move)==0);
    // Multiple groups contend for the same source. A merged group may only
    // consume a prefix of the remaining budget before falling back.
    std::atomic<u64> done{0},blocked{0};
    std::thread workers[8];
    for (int a=0; a<8; ++a) {
        workers[a]=std::thread([&,a]{
            std::string names[128];
            Input in[128];
            Output out[128]{};
            Stats stats{};
            for (int j=0; j<128; ++j) {
                names[j]=std::to_string(a*128+j);
                in[j]={names[j].c_str(),names[j].size(),0,1,1};
            }
            assert(vdb_apply(s,in,out,128,&stats,nullptr)==0);
            for (const auto &item:out) {
                assert(item.revision>=2 && item.revision<=402);
                if (item.status==1) ++done;
                else { assert(item.status==5); ++blocked; }
            }
        });
    }
    for (auto &job:workers) job.join();
    assert(done==400 && blocked==624);
    i64 current[]={600,900,500}, paid[]={50,900,1050}, next[]={0,0,0}, invalid[]={50,900,1051};
    assert(vdb_schedule(s,401,403,3,keys,current,paid,next)!=0);
    assert(vdb_schedule(s,402,403,3,keys,current,invalid,next)!=0);
    assert(vdb_schedule(s,402,403,3,keys,current,paid,floor)!=0);
    u64 duplicate[]={0,0,2};
    assert(vdb_schedule(s,402,403,3,duplicate,current,paid,next)!=0);
    assert(vdb_schedule(s,402,403,3,keys,current,paid,next)==0);
    i64 result[3]{};
    assert(vdb_snapshot(s,result)==403);
    for (int i=0; i<3; ++i) assert(result[i]==paid[i]);
    vdb_free(s);
}
