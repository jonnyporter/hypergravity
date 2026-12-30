// CPU-only regression tests. Add the target GGUF path to check token IDs
// against the pinned llama.cpp b13741 vectors without allocating any VRAM.
#include "draft_tree.hpp"
#include "batch.hpp"
#include "prefix_groups.hpp"
#include <random>
#include "classify.hpp"
#include "label_model.hpp"
#include "passage_index.hpp"
#include "rewind.hpp"
#include "sections.hpp"
#include "guesser.hpp"
#include "series.hpp"
#include "rewrite.hpp"
#include "reply_stream.hpp"
#include "tokenizer.hpp"
#include "muse_layout.hpp"
#include "context_plan.hpp"
#include "crc32c.hpp"
#include "protocol_input.hpp"
#include <sstream>
#include <iostream>
#include <stdexcept>

using namespace perigee;

#define CHECK(x) do { if (!(x)) throw std::runtime_error("line " + std::to_string(__LINE__) + ": " #x); } while (0)

static JsonVal parse(const std::string& s) {
    JsonVal out;
    CHECK(JsonParser::parse(s,out));
    return out;
}

static void grouping_cases() {
    std::mt19937 r(53821);
    auto run=[](const std::vector<std::vector<int32_t>>& inputs,int width,int cost,int expected=-1) {
        std::vector<BatchJob> jobs;
        for(size_t i=0;i<inputs.size();++i) {
            auto& x=inputs[i];
            size_t k=0;
            if(i) k=size_t(std::mismatch(x.begin(),x.end()-1,inputs.front().begin(),inputs.front().end()).first-x.begin());
            jobs.push_back({{x.begin()+k,x.end()},int(i%20)+1,i*121,k});
        }
        PrefixGroups groups(jobs,width,4096,2816,cost);
        if(expected>=0) CHECK(int(groups.slices.size())==expected);
        int64_t saving=-int64_t(jobs.size()-1)*groups.shared;
        std::vector<int> counts(jobs.size());
        for(const auto& s:groups.slices) {
            auto part=PrefixGroups::materialize(jobs,s);
            BatchPlan plan(part,groups.size.width,4096,2816);
            CHECK(plan.first.prefix>=s.prefix && plan.size.full_rows<=groups.size.full_rows &&
                  plan.size.local_rows<=groups.size.local_rows && plan.size.width<=groups.size.width);
            saving+=int64_t(s.jobs.size()-1)*plan.first.prefix;
            CHECK(s.jobs.size()==part.size());
            for(size_t i=0;i<part.size();++i) {
                size_t j=s.jobs[i];
                CHECK(++counts.at(j)==1);
                CHECK(part[i].length()==inputs[j].size() && part[i].limit==jobs[j].limit && part[i].seed==jobs[j].seed);
                for(size_t k=0;k<part[i].length();++k) CHECK(part[i].at(k,part.front())==inputs[j][k]);
            }
        }
        if(!groups.slices.empty()) {
            CHECK(saving==groups.saved && saving>0);
            CHECK(*std::min_element(counts.begin(),counts.end())==1);
        } else CHECK(groups.saved==0);
        return groups.size;
    };
    std::vector<std::vector<int32_t>> grouped;
    for(int j=0;j<24;j++) {
        auto& x=grouped.emplace_back(2100,j%3);
        x.front()=21;
        x.back()=200+j;
    }
    auto before=run(grouped,24,0,0);
    auto after=run(grouped,24,256,3);
    CHECK(before.full_rows>after.full_rows*20 && before.local_rows>after.local_rows*20);
    CHECK(after.width==8 && before.width==24);
    run(grouped,24,1048576,0);
    run({{2,3},{2,3},{2,4}},2,1,0);
    run({{2},{2,3},{2,4},{2,3,4,5},{2,3,4,5},{2,3,4,5}},4,2,2);
    for(int k=0;k<600;++k) {
        std::vector<std::vector<int32_t>> data;
        int n=1+r()%103;
        for(int i=0;i<n;++i) {
            if(i && r()%8==0) {auto copy=data[r()%data.size()];data.push_back(std::move(copy));continue;}
            int a=r()%6,b=r()%4,c=r()%3;
            auto& x=data.emplace_back(1+(r()%77),int(r()%7));
            x.insert(x.begin(),c*13,b);
            x.insert(x.begin(),a*11,a);
            x.insert(x.begin(),k%8,87);
            if(r()%4==0) x.resize(1+r()%x.size());
        }
        std::shuffle(data.begin(),data.end(),r);
        run(data,1+r()%64,1+r()%40);
    }
}

static void section_cases() {
    CHECK(!SectionPlan::valid(0) && !SectionPlan::valid(2048));
    CHECK(SectionPlan::valid(4096) && SectionPlan::valid(65536));
    CHECK(!SectionPlan::valid(4097) && !SectionPlan::valid(131072));
    CHECK(SectionPlan::encoding(4096)!=SectionPlan::encoding(8192));
    std::vector<int32_t> original(130048);
    uint32_t g=77;
    for(auto& x:original) {
        g=g*1664525u+1013904223u;
        x=int32_t(g>>16);
    }
    auto verify=[&](const auto& ids,int target) {
        SectionPlan p(ids,target,&original);
        auto old=SectionPlan::split(original,target);
        int last=0,kept=0,replayed=0,moved=0;
        for(auto& s:p.work) {
            CHECK(s.begin==last && s.size()>0 && s.size()<=target*2);
            CHECK(p.work.size()==1 || s.size()>=target/2);
            auto page=SectionPlan::inputs(ids,s);
            CHECK(int(page.size())==s.end-s.floor());
            CHECK(std::equal(ids.begin()+s.begin,ids.begin()+s.end,page.end()-s.size()));
            if(s.begin) CHECK(std::equal(ids.begin(),ids.begin()+SectionPlan::header,page.begin()));
            if(s.hit()) {
                auto src=std::find_if(old.begin(),old.end(),[&](auto x){return x.begin==s.source;});
                CHECK(src!=old.end() && src->size()==s.size());
                CHECK(page==SectionPlan::inputs(original,*src));
                if(s.end==p.independent) CHECK(ids==original && src->end==s.end);
                else CHECK(src->end!=old.back().end);
                if(src->begin!=s.begin) moved+=s.size();
                kept+=s.size();
            } else if(s.begin) replayed+=SectionPlan::overlap;
            last=s.end;
        }
        int count=0;
        for(auto& c:p.copies) {
            CHECK(std::equal(ids.begin()+c.begin,ids.begin()+c.begin+c.count,original.begin()+c.source));
            count+=c.count;
        }
        CHECK(last==p.independent);
        if(p.keep_rings) kept+=int(ids.size())-last;
        CHECK(int(ids.size())==kept+p.read && kept==count && p.kept==kept);
        CHECK(p.keep_rings==p.work.back().hit() && p.moved==moved && replayed==p.replayed);
        return p;
    };
    for(int n:{4096,8192,12288,65536}) {
        auto p=verify(original,n);
        CHECK(p.copies.size()==1 && p.read==0 && p.keep_rings);
        std::vector<int32_t> ids=original;
        ids[1]+=1;
        CHECK(!verify(ids,n).kept);
        ids=original;
        ids.back()+=1;
        CHECK(!verify(ids,n).keep_rings);
        ids=original;
        ids[62300]+=1;
        auto modified=verify(ids,n);
        CHECK(modified.read>0);
        if(n<=8192) CHECK(!modified.keep_rings && modified.kept>80000);
        ids.insert(ids.begin()+13001,{1,2,3,4});
        auto inserted=verify(ids,n);
        CHECK(!inserted.keep_rings);
        if(n<=8192) CHECK(inserted.moved>50000);
        ids.erase(ids.begin()+504,ids.begin()+12570);
        verify(ids,n);
    }
    for(int n:{1,3,12,4095,4096,4097,8192,8193,8255,100000}) {
        std::vector<int32_t> flat(n,4);
        auto p=verify(flat,4096);
        CHECK(!p.kept);
        SectionPlan q(flat,4096,&flat);
        CHECK(q.kept==n && !q.read && q.keep_rings);
    }
}

static void pooled_cases() {
    {
        std::vector<bool> used(257+3*BatchStep::capacity);
        for(int p:{0,1024,32768}) for(int m=1;m<=BatchStep::capacity;++m) {
            int key=BatchStep::graph_key(m,p);
            CHECK(key>256 && key<int(used.size()) && !used[key]);
            used[key]=true;
        }
    }
    {
        // Each prompt spans 11 pages and each answer spills into a
        // twelfth. Five jobs fit at once. Both groups must finish in
        // parallel, including the last partial group.
        std::vector<BatchJob> jobs;
        for(int j=0;j<8;++j)
            jobs.push_back({std::vector<int32_t>(679,100+j),48,uint64_t(j+1)});
        BatchPlan plan(jobs,8,4096,2816);
        int finished=0;
        auto next=[](const BatchStep& s,const int32_t*,int32_t* out) {
            for(int row=0;row<s.rows;++row) out[row]=int(s.lane[row].seed);
        };
        auto complete=[&](size_t j,const std::vector<int32_t>& output) {
            CHECK(output==std::vector<int32_t>(48,int(j+1)));
            ++finished;
        };
        auto prefill=[](const BatchStep&,const int32_t*,int){};
        auto stats=run_batch(plan,jobs,next,[](int){return false;},complete,
                             prefill,false,nullptr,4352);
        CHECK(finished==8 && stats.steps==96 && stats.paused==0 && stats.peak_pages==60);
    }
    {
        // A 256-job queue can fit every prompt in one go but cannot
        // hold all continuations. Exercise row scatter and per-job stats.
        std::vector<BatchJob> jobs;
        for(int j=0;j<256;++j)
            jobs.push_back({std::vector<int32_t>(51,1000+j),512,uint64_t(j+1)});
        BatchPlan plan(jobs,256,4096,2816);
        for(int pool:{4352,24576,65536}) {
            int finished=0;
            perigee::TokenStatistics info;
            std::vector<bool> seen(jobs.size());
            auto next=[&](const BatchStep& s,const int32_t* ids,int32_t* out) {
                for(int row=0;row<s.rows;++row) {
                    const auto& a=s.lane[row];
                    int job=int(a.seed)-1;
                    if(a.full>=0) { out[row]=-2; info.rows[row]={-1,-1}; continue; }
                    CHECK(job>=0 && job<256);
                    CHECK(ids[row]==job+1000);
                    out[row]=a.generated==118+job%7 ? -1 : job+1000;
                    info.rows[row]={float(a.seed)*.001f,float(a.seed)*.01f};
                }
            };
            auto complete=[&](size_t j,const std::vector<int32_t>& out) {
                CHECK(!seen.at(j) && out.size()==119+j%7 && out.back()==-1);
                seen[j]=true;
                CHECK(std::all_of(out.begin(),out.end()-1,[&](int id){return id==1000+int(j);}));
                ++finished;
            };
            auto prefill=[](const BatchStep&,const int32_t*,int){};
            auto stats=run_batch(plan,jobs,next,[](int id){return id<0;},complete,
                                 prefill,false,&info,pool);
            CHECK(finished==256 && stats.peak_pages*64+256<=pool);
            CHECK(stats.scheduled_width==(pool==4352 ? 32 : pool==24576 ? 128 : 256));
            if(pool==24576) CHECK(stats.steps<340 && stats.paused<3000);
            for(int j=0;j<256;++j) {
                CHECK(info.jobs[j].count==119+j%7);
                CHECK(std::abs(info.jobs[j].max_entropy-.01*(j+1))<1.e-5);
            }
        }
    }
    std::mt19937 random(209175);
    int stalls=0,draft_blocks=0;
    for (int width:{8,17,64,96,128,192,256}) for(int budget:{4352,6400,30720}) {
        std::vector<BatchJob> jobs;
        const int prefix=int(random()%52);
        for (int j=0;j<width+33;++j) {
            int n=1+int(random()%112);
            if(budget==4352 && j==2) n=1229;
            std::vector<int32_t> ids(prefix,23);
            ids.resize(n+prefix,j+100);
            jobs.push_back({std::move(ids),j==2 ? 2049-n : 1+int(random()%113),uint64_t(j+1)});
        }
        BatchPlan plan(jobs,width,4096,2816);
        CHECK(plan.first.prefix==prefix);
        std::vector<int> owners(budget,-1), last(budget,-1), writes(budget,-1);
        std::vector<bool> finished(jobs.size());
        int calls=0,done=0;
        auto access=[&](const BatchStep& step,const int32_t* input,int32_t* output) {
            ++calls;
            CHECK(calls<200000);
            for(int i=0;i<step.rows;++i) {
                const auto& a=step.lane[i];
                if(a.full>=0) {
                    // Parked rows may write only to a private scratch slot.
                    int slot=a.full-prefix;
                    CHECK(!a.seen && slot>=0 && slot<width && a.local==2816+slot);
                    CHECK(writes[slot]!=calls);
                    writes[slot]=calls;
                    if(output) output[i]=-99;
                    continue;
                }
                int id=int(a.seed)-1;
                CHECK(id>=0 && size_t(id)<jobs.size() && !finished[id]);
                auto position=[&](int seen) {
                    int block=-1-a.full+seen/BatchStep::page_rows;
                    CHECK(block>=0 && size_t(block)<std::size(step.page));
                    int offset=step.page[block]*BatchStep::page_rows+seen%BatchStep::page_rows;
                    CHECK(offset>=0 && width+offset<budget && a.local==2816+width);
                    return width+offset;
                };
                int row=position(a.seen);
                CHECK(writes[row]!=calls);
                CHECK(owners[row]<0 || owners[row]==id || finished[owners[row]]);
                owners[row]=id;
                writes[row]=calls;
                last[row]=a.seen;
                if(a.seen+prefix<int(jobs[id].length())) CHECK(input[i]==100+id);
                if(output) output[i]=id%7==1 && a.generated==11 ? -1 : 100+id;
            }
            // The KV writer finishes for all slots before attention.
            // An earlier row can be a speculative child of a later row.
            for(int i=0;i<step.rows;++i) {
                const auto& a=step.lane[i];
                if(a.full>=0) continue;
                const int id=int(a.seed)-1;
                for(int k=0;k<a.seen;k+=BatchStep::page_rows) {
                    const int row=width+step.page[-1-a.full+k/BatchStep::page_rows]*BatchStep::page_rows;
                    CHECK(row<budget && owners[row]==id && last[row]==k);
                }
            }
        };
        auto prefill=[&](const BatchStep& step,const int32_t* input,int n) {
            CHECK(n==step.rows);
            access(step,input,nullptr);
        };
        auto complete=[&](size_t index,const std::vector<int32_t>& out) {
            CHECK(!finished[index]);
            finished[index]=true;
            ++done;
            int n=jobs[index].limit;
            if(index%7==1) n=std::min(n,12);
            CHECK(int(out.size())==n);
            for(int i=0;i<n;++i)
                CHECK(out[i]==(i==11 && index%7==1 ? -1 : int(index)+100));
        };
        BatchProposer propose;
        if(width==8) propose=[&](const BatchStep& step,const int32_t* ids,BatchForecast* guesses,int w) {
            // Exercise sparse owners, including a lane after several page boundaries.
            for(int i=0;i<w;++i) if(guesses[i].strength<64) guesses[i].strength=i%2?0:6;
            BatchDraft d;
            if(!d.prepare(step,ids,guesses,w,71000)) return;
            CHECK(d.pack.padding==step.padding && step.padding==width);
            CHECK(d.bytes()==offsetof(BatchStep,page)+size_t(width)*BatchStep::page_count*sizeof(uint16_t));
            CHECK(std::equal(step.page,step.page+step.padding*BatchStep::page_count,d.pack.page));
            for(int group=0;group<d.pack.blocks;++group) {
                ++draft_blocks;
                const auto block=d.pack.block[group];
                const auto& lane=d.pack.lane[block.begin];
                CHECK(lane.full<0 && d.owners[group]%2==1);
                for(int k=0;k<lane.seen;k+=BatchStep::page_rows) {
                    int page=d.pack.page[-1-lane.full+k/BatchStep::page_rows];
                    CHECK(owners[step.padding+page*BatchStep::page_rows]==int(lane.seed)-1);
                }
                d.tokens[block.begin]=block.end-block.begin-1;
                for(int j=block.begin+1;j<block.end;++j)d.tokens[j]=int(lane.seed)+99;
            }
            d.distribute(guesses,72000);
        };
        auto stats=run_batch(plan,jobs,access,[](int id){return id<0;},complete,
                             prefill,true,nullptr,budget,true,propose);
        CHECK(done==int(jobs.size()) && stats.peak_pages*BatchStep::page_rows+width<=budget);
        stalls+=int(stats.paused);
    }
    CHECK(stalls>0 && draft_blocks>0);
    BatchStep s;
    s.rows=4;
    bool rejected=false;
    try { BatchPages bad(s,4352,2049); } catch (const std::invalid_argument&) { rejected=true; }
    CHECK(rejected);
}

static void forecast_cases() {
    for(int width:{1,2,3,4,5,6,8,9,12,15,16,31,32,33,48,64}) for(bool wrap:{false,true}) {
        std::vector<BatchJob> jobs;
        for(int j=0;j<width+7;++j) {
            int n=(j==0 && wrap)?2600:5+j%13;
            std::vector<int32_t> ids(n);
            for(int k=0;k<n;++k) ids[k]=k<3?99:1+j+k%7;
            jobs.push_back({std::move(ids),j==0 ? 2240 : 1+(j*19)%52,uint64_t(j)});
        }
        BatchPlan plan(jobs,width,8192,2816);
        auto token=[](int id,int index) {
            if(id%3==1 && index==4) return -1;  // stop even inside a verified run
            if(index%113==112) return 40000+id; // force periodic rejections
            return 1+id+(index%5);
        };
        auto simulate=[&](bool look,bool draft=false) {
            bool filled=false;
            std::vector<std::vector<int32_t>> completed(jobs.size());
            auto done=[&](size_t i,const auto& value) {
                CHECK(completed[i].empty() && !value.empty());
                for(int k=0;k<int(value.size());++k) {
                    CHECK(value[k]==token(int(i),k));
                    if(value[k]<0) CHECK(k+1==int(value.size()));
                }
                CHECK(int(value.size())==jobs[i].limit || value.back()<0);
                completed[i]=value;
            };
            auto next=[&](const BatchStep& step,int32_t* input,int32_t* output) {
                for(int s=0;s<step.rows;++s) {
                    const auto& a=step.lane[s];
                    CHECK(step.rows<=(draft ? BatchStep::draft_budget(width,step.prefix) : std::max(width,16)));
                    if(s>=width) filled=true;
                    const int id=int(a.seed);
                    int capacity=0,local=0;
                    for(int i=0;i<width;++i) if(a.full==plan.first.lane[i].full) {
                        capacity=(i+1==width?plan.size.full_rows:plan.first.lane[i+1].full)-a.full;
                        local=(i+1==width?plan.size.local_rows+2816:plan.first.lane[i+1].local)-a.local;
                    }
                    CHECK(a.seen>=0 && a.seen<capacity && a.seen%step.ring<local);
                    for(int j=0;j<s;++j) if(a.full==step.lane[j].full) {
                        const int d=std::abs(a.seen-step.lane[j].seen);
                        CHECK(look && d>0 && a.seed==step.lane[j].seed);
                        CHECK(std::max(a.seen,step.lane[j].seen)<step.ring || d+2048<=step.ring);
                    }
                    if(input[s]) {
                        int pos=step.prefix+a.seen;
                        CHECK(a.generated==std::max(0,pos+1-int(jobs[id].length())));
                        if(pos<int(jobs[id].length())) CHECK(input[s]==jobs[id].tokens[pos]);
                    }
                    output[s]=token(id,a.generated);
                }
            };
            BatchProposer propose;
            if(draft) propose=[&](const BatchStep& step,const int32_t* ids,BatchForecast* guesses,int w) {
                BatchDraft block;
                if(!block.prepare(step,ids,guesses,w,71000)) return;
                const auto& pack=block.pack;
                CHECK(pack.prefix==step.prefix && pack.ring==step.ring);
                CHECK(pack.rows==(pack.blocks>=5 && w>=6 && step.prefix<1024 ? 32 : 16));
                int total=0;
                for(int g=0;g<pack.blocks;++g) {
                    int i=block.owners[g];
                    const auto part=pack.block[g];
                    CHECK(part.begin==total && part.end>=part.begin+2 && part.end<=pack.rows && part.end-part.begin<=16);
                    const auto& a=step.lane[i];
                    CHECK(a.seen+step.prefix>=int(jobs[a.seed].length())-1);
                    for(int r=part.begin;r<part.end;++r) {
                        const auto& lane=pack.lane[r];
                        CHECK(lane.full==a.full && lane.local==a.local && lane.seed==a.seed);
                        CHECK(lane.generated==r-part.begin && lane.seen==a.seen+r-part.begin);
                        CHECK(block.tokens[r]==(r==part.begin ? ids[i] : 71000));
                        // Mix deliberate proposal errors with exact continuations.
                        int k=a.generated+r-part.begin-1;
                        block.tokens[r]=r==part.begin ? part.end-part.begin-1 :
                            k%17==9 ? 70000 : std::max(0,token(int(a.seed),k));
                    }
                    total=part.end;
                }
                CHECK(total==pack.rows);
                block.distribute(guesses,72000);
            };
            auto stats=run_batch(plan,jobs,next,[](int k){return k<0;},done,nullptr,look,
                                 nullptr,0,true,propose);
            CHECK(stats.draft_accepted<=stats.draft_proposed && stats.draft_proposed<=stats.proposed);
            CHECK((stats.draft_accepted>0)==draft);
            for(auto& v:completed) CHECK(!v.empty());
            CHECK(filled==(look && (draft || width>1) && width<16));
            return stats;
        };
        auto baseline=simulate(false),candidate=simulate(true);
        CHECK(baseline.output==candidate.output && baseline.input==candidate.input);
        CHECK(candidate.steps<=baseline.steps && candidate.accepted<=candidate.proposed);
        if(width>1) CHECK(candidate.accepted>0 && candidate.proposed>candidate.accepted);
        if(width<=8) {
            auto helper=simulate(true,true);
            CHECK(baseline.output==helper.output && baseline.input==helper.input);
            CHECK(helper.steps<baseline.steps);
        }
    }
}

static void passage_cases() {
    PassageIndex code("def first_item():\n    # a moderately long\n    # identifier lookup works here\n"
                      "def hidden():\ndef second_item():\ndef ambiguous():\ndef ambiguous():\n");
    CHECK(code.has_locator("Where is first_item defined?"));
    CHECK(code.has_locator("Find the declaration of mod.second_item"));
    CHECK(!code.has_locator("Where is First_Item defined?"));
    CHECK(!code.has_locator("Where is first_item_extra defined?"));
    CHECK(!code.has_locator("Where is ambiguous defined?"));
    CHECK(!code.has_locator("Compare first_item with second_item"));
    CHECK(!code.has_locator("Where are first_item and second_item defined?"));
    CHECK(code.has_locator("Find \"A moderately long identifier lookup works\""));
    CHECK(!code.has_locator("Find \"A moderately long identifier retrieval works\""));
    CHECK(!code.has_locator("Find \"identifier lookup\""));
    auto bytes=[](const std::string& s){ return int(s.size()); };
    {
        PassageIndex members(
            "class Disk:\n"
            "    def read_item(self):\n"
            "        def local_method(): pass\n"
            "        return 1\n"
            "    class Nested:\n"
            "        def read_item(self): return 2\n"
            "class Cache:\n"
            "    def clear_cache(self): pass\n"
            "    # stale line\n"
            "    async def read_item(self): return 3\n"
            "if active:\n"
            "    def read_item(): return 4\n"
            "    def other_method(): pass\n");
        CHECK(members.has_locator("Where is package.Cache.read_item defined?"));
        CHECK(members.has_locator("Find the definition of Nested.read_item"));
        CHECK(!members.has_locator("Where is read_item defined?"));
        CHECK(!members.has_locator("Where is cache.read_item defined?"));
        CHECK(!members.has_locator("Where are Disk.read_item and Cache.read_item defined?"));
        CHECK(!members.has_locator("Where is Disk.clear_cache defined?"));
        auto pair=members.select("Where is the method package.Cache.read_item defined?",120,bytes);
        CHECK(pair.tokens<=120 && pair.spans.size()==2);
        CHECK(pair.excerpts.find("class Cache:")!=std::string::npos);
        CHECK(pair.excerpts.find("return 3")!=std::string::npos);
        CHECK(pair.excerpts.find("return 1")==std::string::npos);
        auto tight=members.select("Where is Cache.read_item defined?",64,bytes);
        CHECK(tight.tokens<=64 && tight.spans.size()==1 && tight.spans[0].first_line==10);
        auto nested=members.select("Where is Nested.read_item defined?",115,bytes);
        CHECK(nested.excerpts.find("return 2")!=std::string::npos);
        CHECK(nested.excerpts.find("return 3")==std::string::npos);
        PassageIndex repeated("class Duplicate:\n    def work(self): pass\n"
                              "class Duplicate:\n    def work(self): pass\n"
                              "def work(): pass\ndef work(): pass\n");
        CHECK(!repeated.has_locator("Where is Duplicate.work defined?"));
    }
    std::string text;
    for (int i=1; i<=2000; ++i) {
        text += "Station A-"+std::to_string(i)+" uses ";
        if (i==392) text += "copper";
        else if (i==1684) text += "birch";
        else text += "other";
        text += "\r\n";
    }
    PassageIndex index(text);
    CHECK(index.passages()==2000);
    auto hit=index.select("name the color at station A-392 and A-1684",256,bytes);
    CHECK(hit.spans.size()==2 && hit.tokens<=256 && hit.tokens==(int)hit.excerpts.size());
    CHECK(hit.excerpts.find("copper")!=std::string::npos && hit.excerpts.find("birch")!=std::string::npos);
    for (auto s:hit.spans) {
        CHECK(s.first_line>=1 && s.last_line>=s.first_line && s.last_line<=2000);
        CHECK(s.begin<s.end && s.end<=(int)text.size());
        CHECK(hit.excerpts.find(text.substr(s.begin,s.end-s.begin))!=std::string::npos);
    }
    CHECK(hit.spans[0].first_line<=392 && hit.spans[0].last_line>=392);
    CHECK(hit.spans[1].first_line<=1684 && hit.spans[1].last_line>=1684);
    CHECK(index.select("nope",1024,bytes).spans.empty());
    auto more=index.select("nope",256,bytes,"copper unverified");
    CHECK(more.spans.size()==1 && more.excerpts.find("copper")!=std::string::npos);
    CHECK(more.excerpts.find("unverified")==std::string::npos);
    CHECK(PassageIndex::can_expand("Which place has a metallic color?"));
    auto small=index.select("station a-392",64,bytes);
    CHECK(small.spans.size()==1 && small.tokens<=64 && small.excerpts.find("copper")!=std::string::npos);
    {
        std::string records;
        for(int j=0;j<200;++j) {
            int a=(71*j+17)%200,b=(187*j+91)%200,c=(11*j+111)%200;
            records+="Route "+std::to_string(110000+a)+" to "+std::to_string(430000+a)+"\n";
            records+="Route "+std::to_string(430000+b)+" to "+std::to_string(810000+b)+"\n";
            records+="Route "+std::to_string(810000+c)+" code "+std::to_string(970000+c)+"\n";
        }
        PassageIndex graph(records);
        for(int k=0;k<200;++k) {
            auto query="code for route "+std::to_string(110000+k);
            auto result=graph.select(query,160,bytes,{},2);
            CHECK(result.depth==2 && result.linked==2 && result.tokens<=160);
            CHECK(result.excerpts.find(std::to_string(970000+k))!=std::string::npos);
            auto short_route=graph.select(query,160,bytes,{},1);
            CHECK(short_route.depth==1 && short_route.linked==1);
            auto narrow=graph.select(query,64,bytes,{},6);
            CHECK(narrow.tokens<=64 && narrow.linked==0 && narrow.depth==0);
        }
        bool bad=false;
        try { graph.select("code",128,bytes,{},7); }
        catch(const std::invalid_argument&) { bad=true; }
        CHECK(bad);
    }
    {
        const std::string a="def a(): pass\n   async def b(): pass\n",b="pub fn p() {}\nfn q() {}\n";
        const std::string c="function y() {}\nexport async function z() {}\n",d="func f() {}\n";
        CHECK(PassageIndex(a+a).language()=="Python");
        CHECK(PassageIndex(b+b).language()=="Rust");
        CHECK(PassageIndex(c+c).language()=="JavaScript or TypeScript");
        CHECK(PassageIndex(d+d+d+d).language()=="Go");
        CHECK(PassageIndex(a+b+c+d).language().empty());
        CHECK(PassageIndex(a).language().empty());
        CHECK(PassageIndex("def a\nfn x\nfunc z\n").language().empty());
    }
    {
        PassageIndex q(
            "class Queue:\n"
            "    def run(self):\n"
            "        \"\"\"Return the complete list\n"
            "        of active worker nodes.\"\"\"\n"
            "    def other(self): pass\n"
            "def run(): pass\ndef finish(): pass\n");
        CHECK(q.has_locator("Find \"Return the complete list of active worker nodes\""));
        CHECK(!q.has_locator("Find \"Return the complete list of standby worker nodes\""));
        auto hit=q.select("Which function says \"Return, the complete list of active worker nodes\"?",260,bytes);
        CHECK(hit.excerpts.find("class Queue:")!=std::string::npos);
        CHECK(hit.excerpts.find("def run(self)")!=std::string::npos);
        CHECK(hit.excerpts.find("active worker nodes")!=std::string::npos);
        CHECK(hit.tokens>0 && hit.tokens<=260);
        auto small=q.select("Find `Return the complete list of active worker nodes`",64,bytes);
        CHECK(small.tokens<=64);
        auto mixed=q.select("Compare \"Return the complete list of active worker nodes\" and `finish`",320,bytes);
        CHECK(mixed.excerpts.find("finish")!=std::string::npos);
    }
    {
        PassageIndex repeated(
            "class Cold:\n"
            "    def cold_open(self):\n"
            "        \"\"\"Read the file with \"encoding\" when opening the dataset.\"\"\"\n"
            "    def unrelated(self): pass\n"
            "def padding(): pass\n"
            "class Warm:\n"
            "    def warm_open(self):\n"
            "        \"\"\"Read the file with 'encoding' when opening the dataset.\"\"\"\n"
            "def end_of_file(): pass\n");
        std::string ask="Which function has \"Read the file with \"encoding\" when opening the dataset\"?";
        CHECK(repeated.has_locator(ask));
        auto found=repeated.select(ask,420,bytes);
        CHECK(found.tokens>0 && found.tokens<=420);
        for (auto text:{"class Cold:", "class Warm:", "def cold_open(", "def warm_open("})
            CHECK(found.excerpts.find(text)!=std::string::npos);
        CHECK(!repeated.has_locator("Find \"Read the file with \"encoding\" when opening the archive\""));
        CHECK(!repeated.has_locator("Find \"Read the file with encoding\" and \"an unrelated thing\""));
        CHECK(repeated.select(ask,64,bytes).tokens<=64);
    }
    {
        PassageIndex ops(
            "def greater(a,b):\n"
            "    \"\"\"Return whether a > b in this order.\"\"\"\n"
            "def gap(): pass\n"
            "def at_least(a,b):\n"
            "    \"\"\"Return whether a >= b in this order.\"\"\"\n"
            "def leave(): pass\n");
        auto found=ops.select("Find \"Return whether a >= b in this order\"",256,bytes);
        CHECK(found.excerpts.find("def at_least")!=std::string::npos);
        CHECK(found.excerpts.find("def greater")==std::string::npos);
    }
    {
        PassageIndex limited(
            "def export_data(source,\n"
            "    first,second,third,fourth,fifth,sixth,seventh,eighth,ninth):\n"
            "    \"\"\"Open the named source document and copy the contents.\"\"\"\n"
            "def another(): pass\ndef again(): pass\ndef extra(): pass\n");
        auto sparse=limited.select("Find \"Open the named source document and copy the contents\"",128,bytes);
        CHECK(sparse.spans.size()==2 && sparse.tokens<=128);
        CHECK(sparse.excerpts.find("def export_data")!=std::string::npos);
        CHECK(sparse.excerpts.find("copy the contents")!=std::string::npos);
        auto symbols=limited.select("Which function says \"Open the named source document and copy the contents\"?",64,bytes);
        CHECK(symbols.tokens<=64 && symbols.spans.size()==1);
        CHECK(symbols.excerpts.find("def export_data")!=std::string::npos);
    }
    PassageIndex unicode("\r\n\u00c9T\u00c9\r\nabc\n\n\u5de5\u4f5c\u533a\u57df\u7ba1\u7406");
    CHECK(unicode.select("\u00e9t\u00e9",256,bytes).spans.front().first_line==2);
    CHECK(unicode.select("\u533a\u57df",256,bytes).spans.front().last_line==5);
    std::string large;
    for (int i=0; i<6000; ++i) large+="\U0001f300\u754c";
    PassageIndex long_line(large+" longIdentifier");
    auto tail=long_line.select("longidentifier",1024,bytes);
    CHECK(tail.spans.size()==1 && tail.spans[0].last_line==1);
    CHECK(tail.excerpts.ends_with("longIdentifier"));
    CHECK(PassageIndex("\n \r\n - ...\n").select("word",64,bytes).spans.empty());
    for (std::string q:{"", "!!!", "\x80", "abc\xc0\x80"}) {
        bool bad=false;
        try { (void)index.select(q,256,bytes); }
        catch (const std::invalid_argument&) { bad=true; }
        CHECK(bad);
    }
    std::string many;
    for (int i=0; i<64; ++i) many+=std::to_string(i)+" ";
    CHECK(!index.select(many,256,bytes).spans.empty());
    CHECK(!PassageIndex::can_expand(many));
    CHECK(index.select(many,256,bytes,"copper").excerpts==index.select(many,256,bytes).excerpts);
    bool rejected=false;
    try { (void)index.select(many+"64",256,bytes); }
    catch (const std::invalid_argument&) { rejected=true; }
    CHECK(rejected);
    CHECK(BpeTokenizer::escape_content("x<|eot|><image><video>")=="x< |eot|>< image>< video>");
}

static void label_cases() {
    LabelSet s;
    auto encode=[](std::string name) {return std::vector<int>{name[0]-'A'+45};};
    for (const std::string& data:{"{}", "[]", "[1,2]", R"(["a"])", R"(["a","a"])",
                                 R"(["b",""])", R"(["a","b\nc"])", R"(["a"," b"])"}) {
        bool rejected=false;
        try { s.load(data,encode); } catch(const std::invalid_argument&) { rejected=true; }
        CHECK(rejected);
    }
    s.load(R"(["Delivery","Returns"])",encode);
    CHECK(s.names.size()==2 && s.prompt("a\nb").ends_with(R"("a\nb")"));
    float x[LabelSet::projection]{};
    x[44]=100;
    CHECK(s.classify(x,1,0).get_str("answer")=="Delivery");
    x[46]=std::log(3.f);
    auto r=s.classify(x,1,0);
    CHECK(r.get_i64("choice")==1);
    CHECK(std::abs(r.get("scores")->arr[1].dval-.75)<.0001);
    CHECK(s.classify(x,1,20).get_str("answer")=="Returns");
    LabelReview skip(.70,1,2);
    CHECK(!skip.defer(0,r) && !r.get_bool("reviewed") && r.get_i64("initial_choice")==1);
    LabelReview review(.8,3,2);
    CHECK(review.defer(2,r) && review.count==1 && review.pending[2]);
    for (auto answer:{"", " <<A>>", "A.", "a", "A B", "Z", "A", " B\n"}) {
        auto row=JsonVal::make_object();
        row.set("answer",JsonVal::make_str(answer));
        row.set("finish_reason",JsonVal::make_str("stop"));
        bool ok=review.resolve(2,s,row);
        CHECK(row.get_bool("reviewed") && row.get_i64("initial_choice")==1);
        CHECK(ok==(std::string(answer)=="A" || std::string(answer)==" B\n"));
        CHECK((row.get_str("finish_reason")=="choice")==ok);
        CHECK(row.get_str("answer")==(!ok ? "" : answer[0]=='A' ? "Delivery" : "Returns"));
    }
    auto cap=JsonVal::make_object();
    cap.set("answer",JsonVal::make_str("A"));
    cap.set("finish_reason",JsonVal::make_str("length"));
    CHECK(!review.resolve(2,s,cap) && cap.get_str("finish_reason")=="length");
    CHECK(cap.get_str("answer").empty() && cap.get_i64("choice")==-1);
    x[45]=NAN;
    bool invalid=false;
    try { s.classify(x,1,20); } catch(const std::runtime_error&) { invalid=true; }
    CHECK(invalid);
}

static void classifier_cases() {
    auto rejects=[](auto f) {
        bool bad=false;
        try { f(); } catch(const std::exception&) {bad=true;}
        CHECK(bad);
    };
    // Two normalized antipodal rows have a closed-form ridge solution.
    RidgeHead tiny;
    tiny.width=16;
    std::vector<float> x(32);
    x[0]=2; x[16]=-3;
    tiny.fit(x,{0,1},2,.5f,8,1);
    CHECK(std::abs(tiny.weights[0]-.4)<1.e-6 && std::abs(tiny.weights[16]+.4)<1.e-6);
    CHECK(tiny.scores(x.data())[0]>0 && tiny.scores(x.data()+16)[0]<0);
    rejects([&]{tiny.fit(x,{0,0},2);});
    rejects([&]{tiny.fit(x,{-1,1},2);});
    rejects([&]{tiny.fit(x,{0,1},2,0);});
    x[5]=std::numeric_limits<float>::quiet_NaN();
    rejects([&]{tiny.fit(x,{0,1},2);});

    LabelModel m;
    CHECK(m.fitting());
    m.identity={99,451,3024,184,0};
    CHECK(m.label("pear")==0 && m.label("apple")==1 && m.label("pear")==0);
    rejects([&]{m.label("");});
    rejects([&]{m.label("invalid\nlabel");});
    rejects([&]{m.label(std::string(257,'x'));});
    CHECK(!LabelModel::valid_layers(0) && LabelModel::valid_layers(16) &&
          !LabelModel::valid_layers(7) && !LabelModel::valid_layers(56));
    std::vector<float> rows(4*LabelModel::channels);
    for(int i=0;i<4;++i) {
        rows[i*LabelModel::channels+i%2]=1.f;
        rows[i*LabelModel::channels+6]=1.f;
    }
    auto raw=rows;
    m.head.fit(rows,{0,1,0,1},2);
    CHECK(m.predict(raw.data()).get_i64("choice")==0);
    CHECK(m.predict(raw.data()+LabelModel::channels).get_i64("choice")==1);
    std::string s=m.encode();
    const auto saved=LabelModel::decode(s,m.identity);
    CHECK(!saved.fitting() && saved.head.weights==m.head.weights &&
          saved.head.center==m.head.center && saved.names==m.names);
    CHECK(saved.predict(raw.data()).dump()==m.predict(raw.data()).dump());
    rejects([&]{LabelModel::decode(s.substr(1),m.identity);});
    rejects([&]{LabelModel::decode(s,{});});
    rejects([&]{LabelModel::decode("",m.identity);});
    s[s.size()/2]^=1;
    rejects([&]{LabelModel::decode(s,m.identity);});
    m.head.center[0]=std::numeric_limits<float>::infinity();
    rejects([&]{m.encode();});
    auto plan=BatchLayout::reserve(1024,64);
    CHECK(plan.width==64 && plan.full_rows==65536 && plan.local_rows==65536);
    CHECK(BatchLayout::reserve(32768,7).local_rows==7*2560);
    rejects([&]{BatchLayout::reserve(32768,0);});
    rejects([&]{BatchLayout::reserve(1024,BatchStep::capacity+1);});
}

static void batch_cases() {
    const auto bad=[](const std::vector<BatchJob>& jobs,int parallel=1) {
        try { (void)BatchPlan(jobs,parallel,1024,2816); return false; }
        catch (const std::invalid_argument&) { return true; }
    };
    const std::vector<BatchJob> one{{{10},1,0}};
    CHECK(bad({}));
    CHECK(bad(one,0) && bad(one,BatchStep::capacity+1));
    CHECK(bad({{{10},0,0}}) && bad({{{},1,0}}));
    CHECK(bad({{{10},1024,0}}) && !bad({{{10},1023,0}}));
    CHECK(bad({{{10},1,0,2}}) && bad({{{10},1,0},{{1},1,0,2}}));
    BatchPlan single(one,1,1024,2816);
    CHECK(single.first.prefix==0 && single.size.local_rows==1 && single.size.full_rows==1);

    // Review a subset after removing a three-token assistant suffix.
    // The first job holds all shared IDs, even when not selected.
    for (int width:{1,2,7,64}) for (bool duplicate:{false,true}) {
        std::vector<BatchJob> queue{{{4,5,6,7,8,21,22,23},3,0}};
        for (int i=1;i<6;++i) {
            if (duplicate || i%2) queue.push_back({{23},3,uint64_t(i),7});
            else queue.push_back({{9+i,21,22,23},3,uint64_t(i),4});
        }
        const BatchPlan full(queue,width,1024,2816);
        for (unsigned mask=0;mask<64;++mask) {
            std::vector<uint8_t> selected(6),completed(6);
            for (int i=0;i<6;++i) selected[i]=bool(mask&(1u<<i));
            try {
                const BatchPlan plan(queue,width,1024,2816,&selected,3);
                CHECK(mask>0 && plan.first.prefix==4);
                CHECK(plan.size.full_rows<=full.size.full_rows && plan.size.local_rows<=full.size.local_rows);
                auto next=[&](const BatchStep& step,int32_t* ids,int32_t* out) {
                    for (int i=0;i<step.rows;++i) {
                        const auto& lane=step.lane[i];
                        if (ids[i]) {
                            CHECK(selected[lane.seed]);
                            CHECK(ids[i]==(lane.generated ? 100 : queue[lane.seed].at(4,queue.front())));
                        }
                        out[i]=100;
                    }
                };
                auto done=[&](size_t i,const auto& output) {CHECK(output.size()==3); ++completed[i];};
                auto stats=run_batch(plan,queue,next,[](int){return false;},done);
                CHECK(stats.input==5*plan.order.size() && completed==selected);
            } catch (const std::invalid_argument&) { CHECK(!mask); }
        }
    }

    // Duplicate inputs still need independent next-token samples. Refill
    // slots with unequal jobs, including private suffixes beyond the ring.
    std::vector<BatchJob> jobs;
    for (size_t i=0; i<77; ++i) {
        std::vector<int32_t> ids(53,4096);
        if (i==1) ids.push_back(700);
        else {
            ids.push_back(700+int(i));
            ids.insert(ids.end(),i==19 ? 3571 : (i==27 ? 2048 : i*13%41),6);
        }
        const size_t reuse=i==0 ? 0 : i%2 ? 53 : 7;
        jobs.push_back({{ids.begin()+reuse,ids.end()},i==0 ? 2066 : 1+int(i*17%31),i,reuse});
    }
    CHECK(BatchPlan({{{1},1,0},{std::vector<int32_t>(2049,7),1,1}},2,4096,2816).first.ring==2560);
    for (int width : {1,2,3,7,16,21,32,47,64}) {
        BatchPlan plan(jobs,width,4096,2816);
        CHECK(plan.size.width==width && plan.first.prefix==53);
        CHECK(plan.first.lane[0].local==2816 && plan.size.local_rows>=2048 && plan.first.ring==2560);
        auto bounds=[&](const BatchLane& lane) {
            int physical=0;
            while (physical<width && plan.first.lane[physical].full!=lane.full) ++physical;
            CHECK(physical<width);
            CHECK(lane.local==plan.first.lane[physical].local);
            const int full_end=physical+1==width ? plan.size.full_rows : plan.first.lane[physical+1].full;
            const int local_end=physical+1==width ? 2816+plan.size.local_rows : plan.first.lane[physical+1].local;
            CHECK(lane.full+lane.seen<full_end && lane.full>=plan.first.prefix);
            CHECK(lane.local+lane.seen%plan.first.ring<local_end && lane.local>=2816);
            return physical;
        };
        std::vector<int> seen(jobs.size()),complete(jobs.size());
        auto next=[&](const BatchStep& step,const int32_t* input,int32_t* output) {
            CHECK(step.rows==width || (width>32 && step.rows==32));
            uint64_t occupied=0;
            for (int slot=0; slot<step.rows; ++slot) {
                const auto& lane=step.lane[slot];
                const auto bit=uint64_t(1)<<bounds(lane);
                CHECK(!(occupied&bit));
                occupied |= bit;
                output[slot]=0;
                if (!input[slot]) continue;
                const auto i=lane.seed;
                CHECK(i<jobs.size() && seen[i]++==lane.seen && !complete[i]);
                const int pos=step.prefix+lane.seen;
                const int length=int(jobs[i].length());
                CHECK(lane.generated==std::max(0,pos+1-length));
                if (pos<length) CHECK(input[slot]==jobs[i].at(pos,jobs.front()));
                else CHECK(input[slot]==10000+int(i)*4096+lane.generated-1);
                output[slot]=i%3==1 && lane.generated==1 ? -1 : 10000+int(i)*4096+lane.generated;
            }
        };
        auto done=[&](size_t i,const auto& output) {
            CHECK(!complete[i]++);
            const int length=i%3==1 ? std::min(2,jobs[i].limit) : jobs[i].limit;
            CHECK(int(output.size())==length);
            CHECK(seen[i]==int(jobs[i].length())-53+length-1);
            CHECK(output[0]==10000+int(i)*4096);
        };
        auto pack=[&](const BatchStep& step,const int32_t* input,int n) {
            CHECK(n>0 && n<=512 && n==step.rows && step.ring==2560 && step.prefix==plan.first.prefix);
            if (step.blocks) {
                int at=0, high=0;
                CHECK(step.blocks<=BatchStep::tile/16+width);
                for (int k=0;k<step.blocks;++k) {
                    const auto [lo,hi]=step.block[k];
                    CHECK(lo==at && hi>lo && hi-lo<=16 && hi<=n);
                    for (int j=lo;j<hi;++j) {
                        const auto& l=step.lane[j];
                        CHECK(l.full==step.lane[lo].full && l.local==step.lane[lo].local);
                        CHECK(l.seen==step.lane[lo].seen+(j-lo));
                        high=std::max(high,step.prefix+l.seen);
                    }
                    at=hi;
                }
                CHECK(high==step.longest && at==n);
            }
            for (int j=0;j<n;++j) {
                const auto& lane=step.lane[j];
                bounds(lane);
                const auto id=lane.seed;
                CHECK(id<jobs.size() && !complete[id] && seen[id]++==lane.seen);
                CHECK(!lane.generated && step.prefix+lane.seen+1<int(jobs[id].length()));
                CHECK(input[j]==jobs[id].at(step.prefix+lane.seen,jobs.front()));
                for (int k=0;k<j;++k) {
                    const auto& prev=step.lane[k];
                    if (prev.local==lane.local) {
                        CHECK(prev.seen<lane.seen && lane.seen-prev.seen+2048<=step.ring);
                        CHECK(prev.seed==id);
                    }
                }
            }
        };
        const auto stats=run_batch(plan,jobs,next,[](int id){return id<0;},done,pack);
        CHECK(stats.chunks>=11 && stats.prefilled>=5619);
        CHECK(stats.steps>=2066 && stats.output>2066 && stats.shared==53);
        for (int n:complete) CHECK(n==1);

        // Direct label scoring also packs each last prompt position.
        // Associate every score with its originating job after a refill.
        std::fill(seen.begin(),seen.end(),0);
        std::fill(complete.begin(),complete.end(),0);
        size_t owner[BatchStep::tile];
        auto evaluate=[&](const BatchStep& s,const int32_t* ids,bool score) {
            bool last=false;
            CHECK(s.rows>=1 && s.rows<=BatchStep::tile);
            for (int row=0;row<s.rows;++row) {
                const auto& lane=s.lane[row];
                bounds(lane);
                size_t id=lane.seed;
                CHECK(id<jobs.size() && seen[id]++==lane.seen);
                const auto pos=size_t(s.prefix+lane.seen);
                CHECK(!complete[id] && pos<jobs[id].length());
                CHECK(ids[row]==jobs[id].at(pos,jobs.front()));
                owner[row]=pos+1==jobs[id].length() ? id : jobs.size();
                last|=owner[row]==id;
            }
            CHECK(last==score);
        };
        auto result=[&](size_t i,int row) {
            CHECK(row>=0 && row<BatchStep::tile && owner[row]==i && !complete[i]++);
        };
        const auto labels=run_labels(plan,jobs,evaluate,result);
        for (int n:complete) CHECK(n==1);
        CHECK(labels.output==0 && labels.input==stats.input);
        CHECK(labels.prefilled==labels.input-jobs.size()*labels.shared);
    }
}

static void rewind_cases() {
    RewindIndex ix;
    CHECK(ix.best(10000) == -1);
    CHECK(ix.select(5120,0) == -1);
    CHECK(!ix.wanted(2048,0,4095,512,4));
    CHECK(!ix.wanted(2048,0,8192,512,0));
    for (int total : {4096,8192,32768,130048,1047552}) {
        for (int kept : {0,131,2048,2987}) {
            for (int slots : {1,4,16}) {
                ix.trim(0);
                int count = 0;
                for (int end=kept+512; end<=total; end+=512) {
                    if (!ix.wanted(end,kept,total,512,slots)) continue;
                    int i = ix.select(end,slots);
                    CHECK(i>=0 && i<slots && !ix.position[i]);
                    CHECK(end>=2048 && total-end>=1024);
                    ix.position[i] = end;
                    ++count;
                }
                CHECK(count<=slots);
                if (!kept) CHECK(count==std::min(slots,total/2048));
            }
        }
    }
    ix.trim(0);
    for (int i=1; i<=16; ++i) ix.position[ix.select(i*2048,4)] = i*2048;
    CHECK(ix.position[ix.best(32768)]==32768);
    CHECK(ix.best(3500)==-1 || ix.position[ix.best(3500)]<=3500);
    CHECK(ix.best(16384)>=0);
    ix.trim(16384);
    CHECK(ix.position[ix.best(32768)]<=16384);
    ix.trim(0);
    CHECK(ix.best(32768)==-1);
}

static void protocol_cases() {
    std::string sample = "123456789";
    CHECK(crc32c(0,sample.data(),sample.size()) == 0xe3069283u);
    for (int i=0; i<3333; ++i) sample.push_back((char)(i*17));
    auto expected = crc32c_portable(0,sample.data(),sample.size());
    for (int i=0; i<24; ++i) {
        auto part = crc32c(0,sample.data(),i);
        CHECK(crc32c(part,sample.data()+i,sample.size()-i)==expected);
    }
    ProtocolInput reader(8);
    std::istringstream lines(std::string("abcdefg\nabcdefgh\n012345678901\n\n") +
                             std::string("a\0b",3) + "\nlast");
    std::string line;
    CHECK(reader.next(lines,line) == ProtocolInput::Line && line == "abcdefg");
    CHECK(reader.next(lines,line) == ProtocolInput::TooLong);
    CHECK(reader.next(lines,line) == ProtocolInput::TooLong);
    CHECK(reader.next(lines,line) == ProtocolInput::Line && line.empty());
    CHECK(reader.next(lines,line) == ProtocolInput::Line && line == std::string("a\0b",3));
    CHECK(reader.next(lines,line) == ProtocolInput::Line && line == "last");
    CHECK(reader.next(lines,line) == ProtocolInput::End);
#ifdef _WIN32
    HANDLE in=0,out=0;
    CHECK(CreatePipe(&in,&out,nullptr,0));
    auto bytes=std::string("abcdefg\r\nabcdefgh\r\n012345678901\n\r\n")+
        std::string("a\0b",3)+"\n1234567\n12345678";
    DWORD sent=0;
    CHECK(WriteFile(out,bytes.data(),DWORD(bytes.size()),&sent,nullptr) && sent==bytes.size());
    CloseHandle(out);
    CHECK(reader.next_pipe(in,line)==ProtocolInput::Line && line=="abcdefg");
    CHECK(reader.next_pipe(in,line)==ProtocolInput::TooLong);
    CHECK(reader.next_pipe(in,line)==ProtocolInput::TooLong);
    CHECK(reader.next_pipe(in,line)==ProtocolInput::Line && line.empty());
    CHECK(reader.next_pipe(in,line)==ProtocolInput::Line && line==std::string("a\0b",3));
    CHECK(reader.next_pipe(in,line)==ProtocolInput::Line && line=="1234567");
    CHECK(reader.next_pipe(in,line)==ProtocolInput::Line && line=="12345678");
    CHECK(reader.next_pipe(in,line)==ProtocolInput::End);
    CloseHandle(in);
#endif
    CHECK(default_cache(131072)==CacheFormat::Fp16 && default_cache(131073)==CacheFormat::Q8);
    CHECK(default_cache(262144)==CacheFormat::Q8 && default_cache(262145)==CacheFormat::Q6);
    CHECK(default_cache(524288)==CacheFormat::Q6 && default_cache(524289)==CacheFormat::Q4);
}

static void json_cases() {
    JsonVal out;
    for (const char* bad : {"00","1.","+1","0.1e","1e+","-","1e309","nan","truefalse",
          R"("\uDFFF")",R"("\uD83D")",R"("\uD83D\uD83D")",R"("\x")",R"("\u123x")",
          "\"\n\"","\"\xff\"","\"\xc0\x80\"","\"\xed\xa0\x80\"","[1,]","{\"a\":1,}"})
        CHECK(!JsonParser::parse(bad,out));
    CHECK(!JsonParser::parse(std::string(110,'[')+std::string(110,']'),out));
    CHECK(parse(R"("\uD83D\uDE80")").sval == "\xf0\x9f\x9a\x80");
    CHECK(parse(R"("\u0000")").sval.size() == 1);
    CHECK(parse("-9223372036854775808").ival == INT64_MIN);
    CHECK(parse("9223372036854775807").ival == INT64_MAX);
    auto obj = parse(R"({"big":1e100,"precise":0.12345678912345678,"emoji":"\ud83d\ude80"})");
    CHECK(obj.get_i64("big",77) == 77);
    CHECK(parse(obj.dump()).get_f64("precise") == obj.get_f64("precise"));
    for (int n=0; n<64; ++n) {
        std::string prefix(n,'x');
        std::string suffix(64-n,'z');
        for (int c=0;c<128;++c) {
            auto value=prefix+char(c)+suffix;
            auto wire=JsonVal::make_str(value).dump();
            CHECK(parse(wire).sval==value);
            if (c<32) CHECK(!JsonParser::parse("\""+value+"\"",out));
        }
        CHECK(!JsonParser::parse("\""+prefix+"\xf0\x90"+suffix+"\"",out));
        auto value=prefix+"\xf0\x9f\x9a\x80"+suffix;
        CHECK(parse(JsonVal::make_str(value).dump()).sval==value);
    }
    auto row=parse(R"({"a":[10,-12,"xyz",null,true,false],"b":{"q\"":44}})");
    CHECK(row.dump(true)==R"({"a": [10, -12, "xyz", null, true, false], "b": {"q\"": 44}})");
    CHECK(parse(row.dump()).dump()==row.dump());
}

static void stream_cases() {
    const std::string rocket = "\xf0\x9f\x9a\x80";
    const std::string input = "abc" + rocket + "aaaxaaab" + rocket + "tail";
    for (size_t split = 0; split <= input.size(); ++split) {
        std::string got;
        ReplyStream s({"aaab"+rocket, "aaax!", "xxx", ""},[&](auto kind, auto piece) {
            CHECK(kind == "text");
            CHECK(parse(JsonVal::make_str(piece).dump()).sval == piece);
            got += piece;
        });
        s.push("text",input.substr(0,split));
        s.push("text",input.substr(split));
        s.push("text","should not leak");
        s.flush();
        CHECK(s.stopped() && got == "abc"+rocket+"aaax");
    }
    std::string text,thought;
    ReplyStream s({"ab","abab"},[&](auto kind,auto piece) {
        (kind == "text" ? text : thought) += piece;
    });
    s.push("text","a");
    s.push("thought","ab");
    s.push("text","b");
    for (char c : rocket) s.push("text",std::string(1,c));
    s.push("text","\xf0\x9f");
    s.flush();
    CHECK(!s.stopped() && text == "ab"+rocket+"\xef\xbf\xbd" && thought == "ab");
}

// Reference prompts rendered from the pinned GGUF template using the
// Jinja sandbox and UTF-8 JSON with insertion-ordered keys.
static void template_cases() {
    BpeTokenizer t;
    auto check = [&](const char* raw, uint64_t fingerprint) {
        auto q=parse(raw);
        auto message=t.format_muse_messages(*q.get("messages"),q.get("tools"),
            q.get_str("reasoning_effort","medium"),"2026-12-28",q.get_bool("add_generation_prompt",true),
            q.get("response_format"),q.get_str("deferred_render_mode")=="tool_name_only");
        uint64_t hash=14695981039346656037ull;
        for (unsigned char c : message) hash=(hash^c)*1099511628211ull;
        CHECK(hash==fingerprint);
    };
    check(R"CASE({"messages":[{"role":"user","content":"Tell me the time in Tokyo."}]})CASE",0x8cf531710a659f81ull);
    check(R"CASE({"messages":[{"role":"user","content":"Tell me the time in Tokyo."}],"tools":[{"type":"function","function":{"name":"time","description":"What time?","parameters":{}}}]})CASE",0x65eb7cb9315d7cc7ull);
    check(R"CASE({"messages":[{"role":"user","content":"Tell me the time in Tokyo."}],"tools":[{"type":"function","function":{"name":"weather","description":"Get temperature for a city","parameters":{"type":"object","properties":{"city":{"type":"string"},"unit":{"type":"string","enum":["C","F"]}},"required":["city"]}}},{"type":"function","function":{"name":"time","description":"What time?","parameters":{}}}]})CASE",0x59785222d97ccdc6ull);
    check(R"CASE({"messages":[{"role":"user","content":"Tell me the time in Tokyo."}],"tools":[{"type":"namespace","name":"world","description":"Search the world","tools":[{"type":"function","function":{"name":"weather","description":"Get temperature for a city","parameters":{"type":"object","properties":{"city":{"type":"string"},"unit":{"type":"string","enum":["C","F"]}},"required":["city"]}}},{"type":"function","function":{"name":"time","description":"What time?","parameters":{}}}]},{"type":"function","function":{"name":"time","description":"What time?","parameters":{}}},{"type":"function","function":{"name":"weather","description":"Get temperature for a city","parameters":{"type":"object","properties":{"city":{"type":"string"},"unit":{"type":"string","enum":["C","F"]}},"required":["city"]}}}]})CASE",0x19fa9436b16be7feull);
    check(R"CASE({"messages":[{"role":"user","content":"Tell me the time in Tokyo."}],"tools":[{"name":"find","defer_loading":true}]})CASE",0x97fc4c87cd312023ull);
    check(R"CASE({"messages":[{"role":"user","content":"Tell me the time in Tokyo."}],"tools":[{"type":"namespace","name":"world","description":"Search the world","tools":[{"type":"function","function":{"name":"weather","description":"Get temperature for a city","parameters":{"type":"object","properties":{"city":{"type":"string"},"unit":{"type":"string","enum":["C","F"]}},"required":["city"]}}},{"type":"function","function":{"name":"time","description":"What time?","parameters":{}}}],"defer_loading":true}]})CASE",0x7f352d3fe501f279ull);
    check(R"CASE({"messages":[{"role":"user","content":"Tell me the time in Tokyo.","timestamp":"2026-01-02","render_timestamp":true}]})CASE",0xf5e9c2c58cc0b5c2ull);
    check(R"CASE({"messages":[{"role":"user","content":"Tell me the time in Tokyo."},{"role":"assistant","content":"Checking.","tool_calls":[{"id":"lookup-01","type":"function","function":{"name":"weather","arguments":{"city":"\u6771\u4eac","unit":"C","details":{"with":true,"count":2,"flags":[12,"de"]}}}}]},{"role":"tool","tool_call_id":"lookup-01","content":"Tokyo is cold."}],"tools":[{"type":"function","function":{"name":"weather","description":"Get temperature for a city","parameters":{"type":"object","properties":{"city":{"type":"string"},"unit":{"type":"string","enum":["C","F"]}},"required":["city"]}}}]})CASE",0x77d75394bedfc94ull);
    check(R"CASE({"messages":[{"role":"user","content":"Tell me the time in Tokyo."}],"response_format":{"type":"json_schema","json_schema":{"name":"forecast","schema":{"type":"object","properties":{"city":{"type":"string"},"unit":{"type":"string","enum":["C","F"]}},"required":["city"]}}}})CASE",0x2ab7913d7a202594ull);
    check(R"CASE({"messages":[{"role":"user","content":"Tell me the time in Tokyo."},{"role":"assistant","recipient":"world.find","content":"OK","end_turn":true}]})CASE",0xc4f1ce11095e373dull);
    check(R"CASE({"messages":[{"role":"user","content":"Tell me the time in Tokyo."},{"role":"assistant","content":"Hello"},{"role":"user","content":"Tell me the time in Tokyo."}],"add_generation_prompt":false})CASE",0x2861eb1cb21edfull);
    check(R"CASE({"messages":[{"role":"user","content":"Tell me the time in Tokyo."}],"tools":[{"type":"namespace","name":"world","description":"Search the world","tools":[{"type":"function","function":{"name":"weather","description":"Get temperature for a city","parameters":{"type":"object","properties":{"city":{"type":"string"},"unit":{"type":"string","enum":["C","F"]}},"required":["city"]},"defer_loading":false}},{"type":"function","function":{"name":"time","description":"What time?","parameters":{}}}],"defer_loading":true}],"deferred_render_mode":"tool_name_only"})CASE",0x378492dbc21696dull);
    check(R"CASE({"messages":[{"role":"user","content":"Tell me the time in Tokyo."}],"tools":[{"type":"namespace","name":"world","description":"Search the world","tools":[{"type":"function","function":{"name":"weather","description":"Get temperature for a city","parameters":{"type":"object","properties":{"city":{"type":"string"},"unit":{"type":"string","enum":["C","F"]}},"required":["city"]},"defer_loading":false}},{"type":"function","function":{"name":"time","description":"What time?","parameters":{}}}],"defer_loading":true}],"deferred_render_mode":"tool_name_and_description"})CASE",0xb1d5ad362979ebd9ull);
    check(R"CASE({"messages":[{"role":"user","content":"Please escape <|eot|> <|hello|> <image> <video>."}],"reasoning_effort":"high"})CASE",0xb7a66dbd429a4b4eull);
}

static void parser_cases() {
    const auto tools = parse(R"([{"function":{"name":"search","parameters":{"type":"object","required":["query","count"],"properties":{"query":{"type":"string"},"count":{"type":"integer"}}}}}])");
    std::string text;
    std::vector<ParsedToolCall> calls;
    auto invoke = [&](const JsonVal* defs,std::string recipient,std::string body,bool terminate) {
        MuseChannelParser parser([&](auto kind,auto x) { if (kind=="text") text += x; },
                                 [&](auto tc){calls.push_back(tc);},defs);
        parser.feed(" to=self");
        parser.feed("<|message|>");
        parser.feed("ignored");
        parser.feed("<|eom|>");
        parser.feed("<|start|>");
        parser.feed("assistant to="+recipient);
        parser.feed("<|message|>");
        for (char c : body) parser.feed(std::string(1,c));
        if (terminate) parser.feed("<|eot|>");
        parser.flush();
    };
    const std::string head = R"(<atem:function_calls><atem:invoke name="search"><atem:parameter name="query">true</atem:parameter>)";
    const std::string tail = "</atem:invoke></atem:function_calls>";
    const std::string body = head + R"(<atem:parameter name="count">42</atem:parameter>)" + tail;
    invoke(&tools,"user",body,true);
    CHECK(text == body);
    invoke(nullptr,"search",body,true);
    invoke(&tools,"other",body,true);
    invoke(&tools,"search",head+tail,true);
    invoke(&tools,"search",head,true);
    invoke(&tools,"search",body,false);
    invoke(&tools,"search",body.substr(0,body.size()-1),true);
    invoke(&tools,"search",body+body,true);
    CHECK(calls.empty());
    invoke(&tools,"search",body,true);
    CHECK(calls.size()==1 && calls[0].name=="search");
    auto args = parse(calls[0].arguments_json);
    CHECK(args.get_str("query")=="true" && args.get_i64("count")==42);
    auto group=parse(R"([{"type":"namespace","name":"code","tools":)" + tools.dump() + "}]");
    auto qualified=body;
    qualified.replace(body.find("search"),6,"code.search");
    invoke(&group,"search",body,true);
    CHECK(calls.size()==1);
    invoke(&group,"code.search",qualified,true);
    CHECK(calls.size()==2 && calls.back().name=="code.search");
    group.arr[0].set("defer_loading",JsonVal::make_bool(true));
    invoke(&group,"code.search",qualified,true);
    CHECK(calls.size()==2);
}

static void lookup_cases() {
    TokenLookup reused;
    std::vector<int32_t> entries;
    for (int i=0; i<17000; ++i) entries.push_back((i*i+3*i)%317);
    auto compare = [&](const std::vector<int32_t>& prefix) {
        TokenLookup cold;
        cold.add(prefix);
        cold.begin(prefix);
        reused.start(prefix);
        for (int i=0; i<120; ++i) {
            auto next = cold.guess(31);
            CHECK(next==reused.guess(31));
            auto tokens = next.first;
            if (tokens.empty() || i%3==0) tokens.push_back(entries[i]);
            cold.said(tokens);
            reused.said(tokens);
        }
        CHECK(reused.size()==cold.size());
    };
    compare(entries);
    compare(entries);
    entries.back()=320;
    compare(entries);
    entries.resize(12291);
    compare(entries);
    compare({1,2,3});
    compare({});
    compare(entries);
}

static void gumbel_cases() {
    static constexpr int count=160000;
    int hist[3]{},same=0;
    // Probabilities .1/.3/.6 after softmax. Repeated absolute positions
    // must use independent draws for distinct token IDs.
    auto pick=[](uint64_t seed,uint64_t pos) {
        float best=-INFINITY;
        int token=-1;
        for(int i=0;i<3;++i) {
            float z=token_gumbel(seed,pos,17+i*2029);
            CHECK(std::isfinite(z));
            float value=logf(i==0 ? 1.f : i==1 ? 3.f : 6.f) + z;
            if(value>best) { token=i; best=value; }
        }
        return token;
    };
    for (int i=0;i<count;++i) {
        int k=pick(i,127);
        CHECK(0<=k && k<3 && k==pick(i,127));
        ++hist[k];
        same+=k==pick(i,128);
    }
    CHECK(std::abs(hist[0]/double(count)-.1)<.005);
    CHECK(std::abs(hist[1]/double(count)-.3)<.006);
    CHECK(std::abs(hist[2]/double(count)-.6)<.006);
    CHECK(std::abs(same/double(count)-.46)<.006);
    DraftScores scores{};
    for(int i=0;i<16;++i) scores.words[0][i]=i+100;
    DraftTree tree;
    std::vector<int32_t> path;
    for(int seed=0;seed<200;++seed) {
        tree.build(scores,1,1,0,1,-1,-2,path,.7f,seed,1);
        CHECK(path.size()==1);
        for(int id=100;id<116;++id)
            CHECK(token_gumbel(seed,1,path[0])>=token_gumbel(seed,1,id));
    }
}

static void tree_cases() {
    DraftScores scores{};
    for (int d=0; d<15; ++d) {
        for (int i=0; i<16; ++i) {
            scores.words[d][i] = 100*d+i+1;
            for (int j=0; j<16; ++j) scores.scores[d][i][j] = (j == i) ? 0.f : -10.f;
        }
    }
    scores.scores[0][0][1] = -0.02f;
    DraftTree tree;
    std::vector<int32_t> proposals;
    tree.build(scores,6,15,0.25f,1.f,-1,-2,proposals);
    int first = tree.child(0,1,proposals), second = tree.child(0,2,proposals);
    CHECK(first > 0 && second > 0 && first != second);
    CHECK(tree.child(second,102,proposals)>0);
    for (int i=1; i<=(int)proposals.size(); ++i) {
        uint32_t mask=1;
        int depth = 0;
        for (int s=i; s; s=tree.parent[s]) {
            CHECK(tree.parent[s]>=0 && tree.parent[s]<s);
            ++depth;
            mask |= 1u<<s;
        }
        CHECK(depth<=6 && tree.layout.depth[i]==depth && tree.layout.visible[i]==mask);
    }
    tree.build(scores,15,15,0.8f,1.f,-1,-2,proposals);
    CHECK(proposals.empty());
    tree.build(scores,15,9,0,1.f,1,2,proposals);
    CHECK(proposals.size()==9 && tree.child(1,101,proposals)<0);
}

static void token_cases(const std::string& model) {
    GgufFile file;
    BpeTokenizer tok;
    CHECK(file.open(model,true) && check_muse_layout(file,false,32768) && tok.load(file));
    {
        DecimalPieces codec;
        codec.load(tok);
        int a,b;
        CHECK(!codec.number(-1,a,b));
        CHECK(codec.find("007")>=0 && tok.decode_token(codec.find("007"))=="007");
        CHECK(codec.find("")<0 && codec.find("9999")<0 && codec.find("x")<0);
        auto records=[&](int lo,int hi) {
            std::string data;
            for (int i=lo;i<hi;++i) {
                data+="row "+std::to_string(i)+" = "+std::to_string(i*3);
                data+=" ; balance = "+std::to_string(8000-i)+" ; state = ";
                data+= (i%2 ? "OK" : "ERR");
                data+="\n";
            }
            return tok.encode(data,false,false);
        };
        SeriesDraft none;
        none.said(records(1,15));
        CHECK(none.guess(32).empty());
        SeriesDraft tracer(&codec);
        tracer.said(records(976,988));
        auto want=records(988,1021);
        CHECK(tracer.guess(3).empty());
        // Read one real token per call, including transitions between
        // 3- and 4-digit values and prefixes inside a split decimal.
        for(size_t i=0;i+63<want.size();++i) {
            const auto guess=tracer.guess(63);
            CHECK(guess.size()==63 && std::equal(guess.begin(),guess.end(),want.begin()+i));
            tracer.said({want[i]});
        }
        const auto hint=tok.encode("Stop at row 990.",false,false);
        SeriesDraft bounded(&codec,&hint);
        bounded.said(records(976,988));
        const auto block=bounded.guess(511);
        CHECK(block.size()>=31 && block.size()<255 &&
              std::equal(block.begin(),block.end(),want.begin()));

        // Fixed-width ranges survive crossing 1000, even when the
        // verifier stops between the digits of the next number.
        auto labels=[&](int start,int stop) {
            std::string text;
            for(int i=start;i>stop;--i)
                text+="package "+std::to_string(i+10000).substr(1)+" shelved\n";
            return tok.encode(text,false,false);
        };
        const auto numbered=tok.encode("Packages 1012 through 0983 inclusive.",false,false);
        SeriesDraft down(&codec,&numbered);
        down.said(labels(1012,1000));
        auto more=labels(1000,983);
        for(size_t i=0;i+31<more.size();++i) {
            auto v=down.guess(31);
            CHECK(v.size()==31 && std::equal(v.begin(),v.end(),more.begin()+i));
            down.said({more[i]});
        }

        tracer.feedback(0);
        CHECK(tracer.guess(31).empty());
        CHECK(!tracer.guess(31).empty());
    }
    int n = 0;
    auto check = [&](std::string input,bool chat,size_t count,uint64_t fingerprint) {
        if (chat) input = tok.format_muse_prompt(input,"medium","2026-12-28");
        auto ids = tok.encode(input,false,chat);
        uint64_t hash = 14695981039346656037ull;
        for (int id : ids) hash = (hash ^ id)*1099511628211ull;
        CHECK(ids.size()==count && hash==fingerprint && tok.decode(ids)==input);
        ++n;
    };
    check("Hello world!\x0a""1.234 1234  33\x09\x09\x0a\x0a  abc_DEF CaMel1Test APIRequest\x0aHello!   \x0a !!@##\x0a\x0a    return []", false, 33, 0x11524b8d155b347dull);
    check("Hello world!\x0a""1.234 1234  33\x09\x09\x0a\x0a  abc_DEF CaMel1Test APIRequest\x0aHello!   \x0a !!@##\x0a\x0a    return []", true, 185, 0xf8a94b4cd7528fccull);
    check("I'll she's we'D I'Ve that'll isn't we'Re LIST_CONST __init__ _abc __1x  1:4()[]\x0a\x0a     hello ", false, 31, 0x41a0838f957ceaf4ull);
    check("I'll she's we'D I'Ve that'll isn't we'Re LIST_CONST __init__ _abc __1x  1:4()[]\x0a\x0a     hello ", true, 183, 0xae8c106dddce4c43ull);
    check("\xc3\xa9l\xc3\xa8ve\xe2\x80\x94\xe4\xbd\xa0\xe5\xa5\xbd \xf0\x9f\x91\xa8\xe2\x80\x8d\xf0\x9f\x92\xbb \xed\x95\x9c\xea\xb5\xad\xec\x96\xb4 \xe3\x80\x82\xd7\xa2\xd7\x91\xd7\xa8\xd7\x99\xd7\xaa\xef\xbc\x81\xd0\x9f\xd1\x80\xd0\xb8\xd0\xb2\xd0\xb5\xd1\x82\xe4\xb8\x96\xe7\x95\x8c\x0a", false, 19, 0x22af53f1f7247190ull);
    check("\xc3\xa9l\xc3\xa8ve\xe2\x80\x94\xe4\xbd\xa0\xe5\xa5\xbd \xf0\x9f\x91\xa8\xe2\x80\x8d\xf0\x9f\x92\xbb \xed\x95\x9c\xea\xb5\xad\xec\x96\xb4 \xe3\x80\x82\xd7\xa2\xd7\x91\xd7\xa8\xd7\x99\xd7\xaa\xef\xbc\x81\xd0\x9f\xd1\x80\xd0\xb8\xd0\xb2\xd0\xb5\xd1\x82\xe4\xb8\x96\xe7\x95\x8c\x0a", true, 171, 0xc3bf230a1cbbc9f3ull);
    check("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", false, 8, 0x0b8893af1fb2c545ull);
    check("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", true, 160, 0x2f6db3eed2d98fa6ull);
    check("a___BBB_XxxFoo? \x09\x09   \x0a \x0a+1e-45 \x0d\x0a \x0a", false, 18, 0xe7f3a216d855361eull);
    check("a___BBB_XxxFoo? \x09\x09   \x0a \x0a+1e-45 \x0d\x0a \x0a", true, 170, 0x31403c336ddc0437ull);
    check("<|", false, 2, 0x07e16007b4a6d4cdull);
    check("<|bad|> aaa <|eot|>", false, 11, 0x28817f2296e29210ull);
    check("<|im_end|><|eot|>", false, 10, 0x65fc45df8c1f61f4ull);
    check("<|eot|>", false, 5, 0x096b123f7c6d883full);
    check("\xd7\xa9\xd7\x9c\xd7\x95\xd7\x9d \xd7\xa2\xd7\x9c\xd7\x99\xd7\x9b\xd7\x9d", false, 5, 0x6d1206b9eaa00674ull);
    check("fran\xc3\xa7""ais \xc3\x87""a reste \xc3\xa9troit", false, 6, 0x353d6be0e2ec0d53ull);
    check("\xd9\x87\xd9\x8a\xd9\x91\xd8\xa7 \xd8\xa3\xd9\x86\xd8\xa7 \xd8\xa8\xd8\xae\xd9\x8a\xd8\xb1", false, 7, 0x26dd460635e16826ull);
    check("\xe0\xa4\xa8\xe0\xa4\xae\xe0\xa4\xb8\xe0\xa5\x8d\xe0\xa4\xa4\xe0\xa5\x87 \xe0\xa4\x86\xe0\xa4\xaa \xe0\xa4\x95\xe0\xa5\x88\xe0\xa4\xb8\xe0\xa5\x87 \xe0\xa4\xb9\xe0\xa5\x88\xe0\xa4\x82?", false, 8, 0x1360d82751902818ull);
    check("\xe7\xb0\xa1\xe5\x96\xae\xe3\x81\xaa\xe6\xbc\xa2\xe5\xad\x97\xe3\x81\xae\xe3\x83\x86\xe3\x82\xb9\xe3\x83\x88 \xed\x95\x9c\xea\xb5\xad\xec\x96\xb4", false, 7, 0xdbddeb1b5f62568eull);
    check("\xf0\x9f\xa7\x91\xf0\x9f\x8f\xbc\xe2\x80\x8d\xf0\x9f\x94\xa7\xe2\x9c\x8c\xf0\x9f\x8f\xbd\xf0\x9f\x98\xb8\x0a\xf0\x9f\x91\xa8\xe2\x80\x8d\xf0\x9f\x91\xa8\xe2\x80\x8d\xf0\x9f\x91\xa6", false, 22, 0x22e8526a3cb7490eull);
    check("\xc3\x8d \xc3\x91 \xd0\x96\xd1\x83\xd0\xb6\xd0\xb0 \xcf\x88\xc7\x89 \xcd\xa1""a", false, 11, 0xd94a5cf3284974a7ull);
    check("foo\xe2\x81\xb4x\xe2\x81\xb4\xe1\xb5\x92\xe1\xb5\x89\xe2\x85\xa3\xce\xb1", false, 11, 0x89c7a2334cd25865ull);
    check("Na\xc3\xafve\xe2\x82\x86\xce\x91\xce\x96\xce\xb1\xce\xb2\xc3\x89\xc3\x89\xc3\xb1\xc3\xb8\xd0\x90\xd0\xb1\xd0\x81\xd0\xa1", false, 15, 0x590d1ca7b9c723acull);
    check("U\xcc\x81T\xcc\x80""Foobar\xe2\xb8\xae", false, 9, 0x27cfcafd378b574full);
    check("we'd THEY'LL We'Re WE'RE we'RE WE'Ll", false, 17, 0x394c9a45b18e88c8ull);
    check(" <|  |>", false, 4, 0x8023d7115b30aef8ull);
    check(std::string(65536,' '), false, 1024, 0x83bcc9e3e9af0325ull);
    check(std::string(8192,'X'), false, 512, 0x6924b87ace23ed25ull);
    check("[]\x0a/\x0a//*\x0d\x0a\xe2\x80\x87""and", false, 7, 0xd92d371be682de68ull);
    check("\xc3\xa9l\xc3\xa8ve \xe5\xad\x97HELLOBar\xe4\xbd\x95\xe8\xaa\x9e!", false, 9, 0x2909e1c07890c618ull);
    BpeTokenizer::ChatCache cache;
    std::string large;
    for (int i=0; i<4096; ++i)
        large += "block_" + std::to_string(i) + ">\ncolumn\t= /abc \xf0\x9f\x9a\x80 \n";
    auto compare = [&](std::string text) {
        std::string rendered=tok.format_muse_prompt(text);
        CHECK(tok.encode_chat(rendered,cache)==tok.encode(rendered,false,true));
    };
    compare(large);
    compare(large);
    compare(large+" suffix");
    const auto cuts=cache.boundaries;
    CHECK(cuts.size()>4);
    for (auto mark : cuts) {
        std::string edited=cache.text;
        if (mark.bytes>=edited.size()) continue;
        edited.replace(mark.bytes,1," /");
        CHECK(tok.encode_chat(edited,cache)==tok.encode(edited,false,true));
        compare(large+" suffix");
    }
    compare("short");
    compare(large);
    std::cout << n << " tokenizer vectors plus incremental boundaries passed\n";
}

static void rewrite_cases() {
    using Ids=std::vector<int32_t>;
    TokenLookup index;
    {
        Ids doc={7,1,2,3,4,5,80,6,1,2,3,4,5,81};
        index.start(doc);
        CHECK(index.prompt_suffix(doc.data()+1,5,14).first==0);
        CHECK(index.prompt_suffix(doc.data(),6,14).first==6);
        CHECK(index.prompt_suffix(doc.data()+7,6,14).first==13);
        index.follow(doc);
        index.said(doc);
        CHECK(index.prompt_suffix(doc.data(),6,14).first==6);
        CHECK(index.prompt_suffix(doc.data()+7,6,14).first==13);
        CHECK(index.prompt_suffix(doc.data()+1,5,14).first==0);
        CHECK(index.prompt_suffix(doc.data(),4,14).first==0);
        CHECK(!index.copying_input(14));
        index.said(Ids(doc.begin(),doc.begin()+8));
        CHECK(index.copying_input(14));
        CHECK(!index.copying_input(8));
        index.said({404});
        CHECK(!index.copying_input(14));
        index.start(Ids{9,8,7,6,5,4,3,2,712});
        index.said(Ids{9,8,7,6,5,4,3,2});
        CHECK(index.copying_input(9));
        index.said(Ids{5,6,7,8,5,6,7,8,5,6,7,8});
        CHECK(!index.copying_input(9));
        index.clear();
    }
    for(int n:{0,1,2,4,8,12}) for(int m:{0,1,3,9,12}) {
        if (!n && !m) continue;
        Ids src(7,9),out;
        for (int r=0;r<12;++r) {
            for(int i=0;i<n;++i) src.push_back(123+i);
            for(int i=0;i<m;++i) out.push_back(234+i);
            for(int i=0;i<8;++i) {
                int item=i==6 ? 400+r : 50+i;
                src.push_back(item);
                out.push_back(item);
            }
        }
        RewriteDraft rewrite(&src);
        rewrite.track(7,7);
        int row=m+8;
        rewrite.said(Ids(out.begin(),out.begin()+row),index);
        CHECK(rewrite.guess(64).empty());
        rewrite.said(Ids(out.begin()+row,out.begin()+row*3),index);
        for(int offset=row*3;offset<int(out.size())-row;++offset) {
            auto guess=rewrite.guess(63);
            CHECK(!guess.empty() && guess.size()<=63);
            CHECK(guess.size()<=out.size()-offset);
            CHECK(std::equal(guess.begin(),guess.end(),out.begin()+offset));
            rewrite.said({out[offset]},index);
        }
        rewrite.feedback(1);
        CHECK(rewrite.guess(63).empty());
        RewriteDraft inactive(nullptr);
        inactive.track(7,7);
        inactive.said(out,index);
        CHECK(inactive.guess(63).empty());
    }
    // A shared delimiter with a different left context must not match.
    for(int insert:{0,1}) {
        Ids src,out;
        for(int r=1;r<=12;++r) {
            for(int id:{1,2,3,4,5,100+r,8,9,10,8,11,12}) {
                src.push_back(id);
                out.push_back(id);
            }
            src.insert(src.end(),{8,14,15,16,17,18});
            if (!insert) src.push_back(19);
            out.insert(out.end(),{50,51,8,14,15,16,17,18});
            if (!insert) out.push_back(19);
        }
        index.start(src);
        RewriteDraft implicit(&src);
        implicit.said(Ids(out.begin(),out.begin()+70),index);
        auto seq=implicit.guess(63);
        CHECK(seq.size()==63 && std::equal(seq.begin(),seq.end(),out.begin()+70));
        index.clear();
    }
    // Missing right anchors, document boundaries and unhelpful matches.
    Ids source(64,7);
    RewriteDraft short_doc(&source);
    short_doc.track(100,10);
    short_doc.track(6,7);
    short_doc.track(60,20);
    short_doc.said(Ids(46,8),index);
    CHECK(short_doc.guess(64).empty());
}

int main(int argc, char** argv) {
    try {
        rewrite_cases();
        rewind_cases();
        classifier_cases();
        batch_cases();
        label_cases();
        section_cases();
        grouping_cases();
        forecast_cases();
        pooled_cases();
        passage_cases();
        protocol_cases();
        json_cases();
        stream_cases();
        template_cases();
        parser_cases();
        tree_cases();
        gumbel_cases();
        lookup_cases();
        if (argc>1) token_cases(argv[1]);
        if (argc>2) {
            GgufFile df;
            CHECK(df.open(argv[2],false) && check_muse_layout(df,true,32768));
            GgufFile target;
            CHECK(target.open(argv[1],false));
            CHECK(target.file_id().size == target.file_size() && target.file_id() != df.file_id());
            GgufReaders readers;
            const size_t bytes=4*1024*1024+133;
            std::vector<uint8_t> copy(bytes);
            for (auto* file:{&target,&df,&target}) {
                readers.bind(*file);
                const auto& tensor=file->require_tensor(file==&df ? "fc.weight" : "token_embd.weight");
                CHECK(tensor.n_bytes()>=bytes+1773);
                const auto* raw=static_cast<const uint8_t*>(file->tensor_data(tensor));
                for (int off:{1,37,1773}) {
                    readers.copy(*file,copy.data(),raw+off,bytes);
                    CHECK(!std::memcmp(copy.data(),raw+off,bytes));
                }
            }
            ContextPlan q(target,&df,1048576,CacheFormat::Q4,true,2816);
            ContextPlan f(target,&df,1048576,CacheFormat::Fp16,false,2816);
            CHECK(q.weights + q.mapped == f.weights && q.mapped > 0 && !f.mapped);
            CHECK(q.full == 3744ull*1048576 && f.full == 13312ull*1048576);
            CHECK(q.device_bytes() < 22ull*1024*1048576 && f.device_bytes() > 24ull*1024*1048576);
        }
        std::cout << "Perigee CPU tests passed\n";
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "Test failed: " << e.what() << '\n';
        return 1;
    }
}
