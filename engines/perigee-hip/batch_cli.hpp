#pragma once
#include "batch.hpp"
#include "label_model.hpp"
#include "muse_engine.hip"
#include "protocol_input.hpp"
#include "reply_stream.hpp"
#include <filesystem>
#include <fstream>
#include <memory>

namespace perigee {

struct BatchFile {
    // Experimental forced prefix for direct extraction. A real prompt
    // suffix, included in input counts and processed by the target.
    static constexpr char answer_header[]=" to=user<|message|>";
    bool direct_answer=false;
    static void prime(MuseChannelParser& parser) {
        parser.feed(" to=user");
        parser.feed("<|message|>");
    }
    std::vector<BatchJob> jobs;
    std::vector<JsonVal> ids;
    size_t stable=0;
    LabelSet labels;
    LabelModel* model=nullptr;
    std::vector<int> targets;
    std::vector<std::string> texts;
    size_t suffix=0;

    // Validate every line and reserve space for all requested outputs
    // before loading weights or emitting any partial results.
    void read(const std::string& path, BpeTokenizer& tokenizer, const std::string& document,
              const std::string& effort, const std::string& date,
              int context, int limit, int64_t seed, bool cache_document, bool review=false,
              const JsonVal* items=nullptr, const std::atomic<bool>* stop=nullptr) {
        std::ifstream input;
        std::unique_ptr<ProtocolInput> reader;
        if (items) {
            if (!items->is_array() || items->arr.empty() || items->arr.size()>4096)
                throw std::invalid_argument("expected an array of 1 to 4096 jobs");
        } else {
            const std::filesystem::path file{std::u8string(path.begin(),path.end())};
            input.open(file,std::ios::binary);
            if (!input) throw std::invalid_argument("cannot open batch file");
            reader=std::make_unique<ProtocolInput>();
        }
        const bool classify=!labels.names.empty() || model;
        const bool training=model && model->fitting();
        std::vector<int32_t> header;
        if (model) {
            if (!labels.names.empty() || cache_document || review)
                throw std::invalid_argument("incompatible classifier settings");
            header=tokenizer.encode("<|start|>user<|message|>",false,true);
        }
        const std::string direct=answer_header;
        if(classify && direct_answer) throw std::invalid_argument("Direct generation does not classify");
        std::vector<int32_t> suffix_ids;
        if (review) {
            suffix_ids=tokenizer.encode(direct,false,true);
            if (!classify || suffix_ids.empty()) throw std::invalid_argument("missing classification suffix");
            suffix=suffix_ids.size();
        }
        BpeTokenizer::ChatCache cache;
        std::vector<int32_t> document_ids;
        if (cache_document) {
            auto partial=tokenizer.format_muse_prompt(document,effort,date,nullptr,false);
            constexpr std::string_view end="<|eot|>";
            if (!partial.ends_with(end)) throw std::invalid_argument("invalid document template");
            partial.resize(partial.size()-end.size());
            document_ids=tokenizer.encode_chat(std::move(partial),cache);
        }
        std::string line;
        size_t number=0;
        size_t retained=0;
        for (;;) {
            if (stop && stop->load(std::memory_order_relaxed)) throw BatchCancelled{};
            if (items && number>=items->arr.size()) break;
            ++number;
            auto reject=[&](const char* message) {
                throw std::invalid_argument("batch line "+std::to_string(number)+" "+message);
            };
            JsonVal parsed;
            if (!items) {
                auto state=reader->next(input,line);
                if (state==ProtocolInput::End) break;
                if (state!=ProtocolInput::Line) reject("exceeds 8 MiB");
                if (number==1 && line.starts_with("\xef\xbb\xbf")) line.erase(0,3);
                if (line.empty() || line=="\r") continue;
                if (!JsonParser::parse(line,parsed)) reject("needs a JSON object");
            }
            const JsonVal& row=items ? items->arr[number-1] : parsed;
            if (!row.is_object() ||
                !row.has("prompt") || !row.get("prompt")->is_string() ||
                row.get("prompt")->sval.empty() || row.get("prompt")->sval.find('\0')!=std::string::npos)
                reject("needs a nonempty string prompt");
            for (const auto& [key,value] : row.obj) {
                if (key=="label" && training) {
                    if (!value.is_string()) reject("needs a string label");
                } else if (key=="id") {
                    if (value.type!=JsonVal::JInt && !value.is_string()) reject("has invalid id");
                } else if (key=="max_tokens" || key=="seed") {
                    if (classify) reject("classifications only accept prompt and id");
                    if (value.type!=JsonVal::JInt) reject("needs integer max_tokens and seed");
                } else if (key!="prompt") reject("has an unknown option");
            }
            if (training) {
                if (!row.has("label")) reject("needs a training label");
                if (jobs.size()>=LabelModel::max_examples) reject("exceeds 32,768 training examples");
                targets.push_back(model->label(row.get("label")->sval));
            }
            const int64_t budget=classify && !review ? 1 : row.get_i64("max_tokens",limit);
            if (budget<1 || budget>=context) reject("has invalid output length");
            const auto& prompt=row.get("prompt")->sval;
            std::string text=document.empty() ? "" : document+"\n\n";
            std::vector<int32_t> features;
            if (model) {
                if(model->cascade.text) {
                    if(prompt.size()>lexical::max_text) reject("lexical text exceeds 4096 bytes");
                    texts.push_back(prompt);
                }
                // Parse the item as ordinary text, including literal spellings
                // of special tokens. Only the fixed wrapper is structural.
                features=header;
                auto body=tokenizer.encode(text+prompt,false,false);
                features.insert(features.end(),body.begin(),body.end());
                features.push_back(tokenizer.eot_id);
            } else {
                if (classify) text+=labels.prompt(prompt);
                else text+=prompt;
                auto rendered=tokenizer.format_muse_prompt(text,effort,date);
                if (classify || direct_answer) rendered+=direct;
                tokenizer.encode_chat(std::move(rendered),cache);
            }
            const auto& tokens=model ? features : cache.ids;
            if (tokens.empty() || tokens.size()+budget>size_t(context)) reject("exceeds --ctx");
            if (review) {
                if (tokens.size()<=suffix || !std::equal(suffix_ids.rbegin(),suffix_ids.rend(),tokens.rbegin()))
                    reject("classification suffix tokenization changed");
                retained+=labels.names.size()*sizeof(double)+1;
            }
            size_t reused=0;
            if (!jobs.empty()) {
                const auto& first=jobs.front().tokens;
                reused=std::mismatch(tokens.begin(),tokens.end()-1,first.begin(),first.end()).first-tokens.begin();
            } else if (cache_document) {
                stable=std::mismatch(tokens.begin(),tokens.end()-1,document_ids.begin(),document_ids.end()).first
                       -tokens.begin();
            }
            retained+=(tokens.size()-reused)*sizeof(int32_t)+sizeof(BatchJob)+sizeof(JsonVal);
            if (row.has("id")) retained+=row.get("id")->sval.size();
            if (retained>256u*1024*1024) reject("exceeds 256 MiB of retained batch data");
            ids.push_back(row.has("id") ? *row.get("id") : JsonVal::make_int(jobs.size()));
            jobs.push_back({{tokens.begin()+reused,tokens.end()},int(budget),
                            uint64_t(row.get_i64("seed",seed)),reused});
        }
        if (input.bad()) throw std::invalid_argument("cannot read batch file");
        if (jobs.empty()) throw std::invalid_argument("batch file has no requests");
        if (training && model->names.size()<2)
            throw std::invalid_argument("training requires at least two distinct labels");
    }

    JsonVal result(size_t index, BpeTokenizer& tokenizer, const std::vector<int32_t>& output) const {
        std::string answer;
        ReplyStream stream({},[&](const auto&,const std::string& text) {answer+=text;});
        MuseChannelParser parser([&](const std::string& kind,const std::string& text) {
            if (kind=="text") stream.push(kind,text);
        },nullptr,nullptr);
        if(direct_answer) prime(parser);
        for (auto id : output) parser.feed(tokenizer.decode_token(id));
        parser.flush();
        stream.flush();
        const bool ended=!output.empty() && tokenizer.is_eog(output.back());
        JsonVal obj=JsonVal::make_object();
        obj.set("index",JsonVal::make_int(index));
        obj.set("id",ids[index]);
        obj.set("input_tokens",JsonVal::make_int(jobs[index].length()));
        obj.set("output_tokens",JsonVal::make_int(output.size()));
        obj.set("finish_reason",JsonVal::make_str(!ended ? "length" : answer.empty() ? "empty" : "stop"));
        obj.set("answer",JsonVal::make_str(std::move(answer)));
        return obj;
    }
};

} // namespace perigee
