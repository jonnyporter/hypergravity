// Short-text CPU classifier. This target has no model or GPU dependency.
#include "lexical.hpp"
#include "json.hpp"
#include "protocol_input.hpp"
#include <charconv>
#include <chrono>
#include <iostream>

namespace {
using namespace perigee::lexical;
using J=perigee::JsonVal;
using Clock=std::chrono::steady_clock;
constexpr size_t max_line=32u<<20;

double elapsed(Clock::time_point start) {
    return std::chrono::duration<double,std::milli>(Clock::now()-start).count();
}

struct Options {
    std::string batch,fit,classifier;
    int workers=6;
    bool serve=false,scores=false;
};

Options parse(int argc,char** argv) {
    Options opt;
    for(int i=1;i<argc;++i) {
        std::string key=argv[i];
        auto next=[&]() {
            require(i+1<argc && argv[i+1][0],"Missing option value");
            return std::string(argv[++i]);
        };
        if(key=="--batch") opt.batch=next();
        else if(key=="--fit-labels") opt.fit=next();
        else if(key=="--classifier") opt.classifier=next();
        else if(key=="--batch-stdio") opt.serve=true;
        else if(key=="--scores") opt.scores=true;
        else if(key=="--threads") {
            auto s=next();
            auto r=std::from_chars(s.data(),s.data()+s.size(),opt.workers);
            require(r.ec==std::errc{} && r.ptr==s.data()+s.size() && opt.workers>=1 &&
                    opt.workers<=64,"Use 1 to 64 threads");
        } else throw std::runtime_error("Unknown option "+key);
    }
    require(opt.fit.empty()!=opt.classifier.empty(),"Choose --fit-labels or --classifier");
    require(opt.serve==opt.batch.empty(),"Choose --batch or --batch-stdio");
    require(opt.fit.empty() || (!opt.scores && !opt.serve),"Fit with --batch and omit --scores");
    return opt;
}

J parse_json(const std::string& line) {
    J v;
    require(line.size()<=max_line && perigee::JsonParser::parse(line,v) && v.type==J::JObject,
            "Expected a UTF-8 JSON object (limit 32 MiB)");
    return v;
}

void validate_id(const J* id) {
    require(!id || id->type==J::JInt || (id->type==J::JString && id->sval.size()<=512),
            "Use an integer or a short string ID");
}

struct Batch {
    std::vector<std::string> texts,labels;
    std::vector<int> y;
    J ids=J::make_array();
    size_t bytes=0;

    void add(J&& row,bool fit) {
        require(texts.size()<max_rows && row.type==J::JObject,"Invalid job or too many jobs");
        J *prompt=row.mutable_field("prompt"),*label=row.mutable_field("label"),*id=row.mutable_field("id");
        validate_id(id);
        require(prompt && prompt->type==J::JString && prompt->sval.size()<=max_text,
                "Each job needs a prompt of at most 4096 bytes");
        bytes+=prompt->sval.size()+(id?id->sval.size():0);
        require(bytes<=max_line,"Batch exceeds 32 MiB");
        if(!fit) ids.arr.push_back(id?std::move(*id):J::make_int(texts.size()));
        texts.push_back(std::move(prompt->sval));
        if(fit) {
            require(label && label->type==J::JString && !label->sval.empty() &&
                    label->sval.size()<=256,"Expected a nonempty label up to 256 bytes");
            auto it=std::find(labels.begin(),labels.end(),label->sval);
            y.push_back(int(it-labels.begin()));
            if(it==labels.end()) {
                require(labels.size()<max_classes,"Too many classes");
                labels.push_back(label->sval);
            }
        } else require(!label,"Drop training labels for prediction");
        require(row.obj.size()==1+size_t(id!=nullptr)+size_t(fit),"Unexpected job field");
    }
};

Batch read_file(const Options& opt) {
    std::ifstream file(std::filesystem::path(opt.batch),std::ios::binary);
    require(file.good(),"Cannot read JSONL file");
    std::string line;
    Batch b;
    perigee::ProtocolInput input(64u<<10);
    for(;;) {
        auto state=input.next(file,line);
        if(state==perigee::ProtocolInput::End) break;
        require(state==perigee::ProtocolInput::Line,"JSONL record exceeds 64 KiB");
        if(line.empty() || line=="\r") continue;
        b.add(parse_json(line),!opt.fit.empty());
    }
    require(file.eof() && !b.texts.empty(),"Empty or unreadable batch");
    return b;
}

J info(const Model& model,const char* event) {
    auto out=J::make_object();
    out.set("event",J::make_str(event));
    auto names=J::make_array();
    for(const auto& name:model.labels) names.arr.push_back(J::make_str(name));
    out.set("label_names",std::move(names));
    out.set("features",J::make_int(model.terms.size()));
    return out;
}

void send(const J& v) {
    std::cout<<v.dump()<<'\n'<<std::flush;
    require(bool(std::cout),"Output failed");
}

void predict(const Model& model,const Options& opt,Batch& b,const J* id=nullptr,bool compact=false,
             Workers* resident=nullptr) {
    validate_id(id);
    int n=int(b.texts.size()),c=int(model.labels.size());
    require(n>0,"Empty batch");
    auto start=Clock::now();
    std::vector<Result> predictions(n);
    std::vector<float> scores(opt.scores?n*c:0);
    parallel(n,opt.workers,16,[&](int i) {
        predictions[i]=model.predict(b.texts[i],opt.scores?scores.data()+i*c:nullptr);
    },resident);
    const double cost=elapsed(start);
    J out=compact ? J::make_object() : info(model,"results");
    if(compact) out.set("event",J::make_str("choices"));
    if(id) out.set("id",*id);
    out.set("predict_ms",J::make_double(cost));
    if(!compact) out.set("ids",std::move(b.ids));
    J choices=J::make_array(),answers=J::make_array(),margins=J::make_array(),raw=J::make_array();
    choices.arr.reserve(n);
    if(!compact) {
        margins.arr.reserve(n);
        answers.arr.reserve(n);
        if(opt.scores) raw.arr.reserve(n);
    }
    for(int i=0;i<n;++i) {
        auto p=predictions[i];
        choices.arr.push_back(J::make_int(p.label));
        if(compact) continue;
        answers.arr.push_back(J::make_str(model.labels[p.label]));
        margins.arr.push_back(J::make_double(p.margin));
        if(opt.scores) {
            J v=J::make_array();
            v.arr.reserve(c);
            for(int j=0;j<c;++j) v.arr.push_back(J::make_double(scores[i*c+j]));
            raw.arr.push_back(std::move(v));
        }
    }
    out.set("choices",std::move(choices));
    if(compact) {
        send(out);
        return;
    }
    out.set("answers",std::move(answers));
    out.set("margins",std::move(margins));
    if(opt.scores) out.set("raw_scores",std::move(raw));
    send(out);
}

void serve(const Model& model,const Options& opt) {
    std::string line;
    perigee::ProtocolInput input(max_line);
    Workers resident(opt.workers);
    send(info(model,"ready"));
    for(;;) {
        auto state=input.next(std::cin,line);
        if(state==perigee::ProtocolInput::End) break;
        try {
            require(state==perigee::ProtocolInput::Line,"Request exceeds 32 MiB");
            auto request=parse_json(line);
            auto cmd=request.get_str("cmd");
            if(cmd=="quit") return;
            if(cmd=="classify") {
                auto texts=request.mutable_field("texts");
                require(!opt.scores && texts && texts->type==J::JArray &&
                        texts->arr.size()<=max_rows && request.obj.size()==2+(request.get("id")!=nullptr),
                        "Expected texts with up to 32768 entries, without --scores");
                Batch b;
                b.texts.reserve(texts->arr.size());
                for(auto& item:texts->arr) {
                    require(item.type==J::JString && item.sval.size()<=max_text,"Invalid text");
                    b.texts.push_back(std::move(item.sval));
                }
                predict(model,opt,b,request.get("id"),true,&resident);
                continue;
            }
            auto jobs=request.mutable_field("jobs");
            require(cmd=="batch" && jobs && jobs->type==J::JArray &&
                    request.obj.size()==2+(request.get("id")!=nullptr),"Expected batch with jobs");
            Batch batch;
            require(jobs->arr.size()<=max_rows,"Too many jobs");
            batch.texts.reserve(jobs->arr.size());
            batch.ids.arr.reserve(jobs->arr.size());
            for(auto& row:jobs->arr) batch.add(std::move(row),false);
            predict(model,opt,batch,request.get("id"),false,&resident);
        } catch(const std::runtime_error& e) {
            J err=J::make_object();
            err.set("event",J::make_str("error"));
            err.set("message",J::make_str(e.what()));
            send(err);
        }
    }
}
} // namespace

int main(int argc,char** argv) try {
    std::ios::sync_with_stdio(false);
    std::cin.tie(nullptr);
    if(argc==2 && std::string_view(argv[1])=="--help") {
        std::cout<<"perigee_text --fit-labels NEW.pgt --batch train.jsonl [--threads 6]\n"
                 <<"perigee_text --classifier FILE.pgt (--batch test.jsonl | --batch-stdio) "
                 <<"[--threads 6] [--scores]\n";
        return 0;
    }
    auto opt=parse(argc,argv);
    if(!opt.fit.empty()) {
        auto b=read_file(opt);
        auto start=Clock::now();
        auto model=Model::fit(b.texts,b.y,b.labels,opt.workers);
        double train=elapsed(start);
        start=Clock::now();
        model.save(opt.fit);
        double save=elapsed(start);
        auto out=info(model,"trained");
        out.set("examples",J::make_int(b.texts.size()));
        out.set("train_ms",J::make_double(train));
        out.set("save_ms",J::make_double(save));
        send(out);
    } else {
        auto model=Model::load(opt.classifier);
        if(opt.serve) serve(model,opt);
        else {
            auto b=read_file(opt);
            predict(model,opt,b);
        }
    }
    return 0;
} catch(const std::exception& e) {
    std::cerr<<"perigee_text: "<<e.what()<<"\n";
    return 1;
}
