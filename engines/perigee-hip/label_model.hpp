#pragma once

#include "gguf.hpp"
#include "crc32c.hpp"
#include "json.hpp"
#include "ridge.hpp"
#include "cascade.hpp"
#include <filesystem>
#include <fstream>
#include <string>

namespace perigee {

// Saved heads are local to the physical target file, like KV checkpoints.
// No input examples or per-item representations are written to the file.
struct LabelModel {
    static constexpr size_t max_examples=32768;
    static constexpr int channels=6656;
    static constexpr size_t max_bytes=4u<<20;
    ModelFileId identity{};
    int layers=16;
    std::vector<std::string> names;
    RidgeHead head;
    Cascade cascade;
    bool fitting() const { return head.weights.empty(); }
    static bool valid_layers(int n) { return n>=4 && n<=52 && n%4==0; }

    int label(const std::string& value) {
        if (value.empty() || value.size()>256 || value.front()==' ' || value.back()==' ' ||
            std::any_of(value.begin(),value.end(),[](unsigned char c) {return c<32 || c==127;}))
            throw std::invalid_argument("expected a single-line label of 1 to 256 bytes");
        auto it=std::find(names.begin(),names.end(),value);
        if (it!=names.end()) return int(it-names.begin());
        if (names.size()>=128) throw std::invalid_argument("too many labels (maximum 128)");
        names.push_back(value);
        return int(names.size())-1;
    }

    void validate() const {
        if (identity.size==0 || !valid_layers(layers) ||
            names.size()<2 || names.size()>128 || head.width!=channels ||
            head.classes!=int(names.size()) || head.center.size()!=channels ||
            head.weights.size()!=names.size()*channels)
            throw std::invalid_argument("inconsistent classifier dimensions or model identity");
        auto finite=[](float x) {return std::isfinite(x) && std::abs(x)<1.e6f;};
        if (!std::all_of(head.center.begin(),head.center.end(),finite) ||
            !std::all_of(head.weights.begin(),head.weights.end(),finite))
            throw std::invalid_argument("invalid classifier weight");
    }

    JsonVal predict(const float* row) const {
        return decision(head.scores(row));
    }

    JsonVal decision(const std::vector<float>& values) const {
        const size_t top=std::max_element(values.begin(),values.end())-values.begin();
        auto scores=JsonVal::make_array();
        float second=-std::numeric_limits<float>::infinity();
        for (size_t i=0;i<names.size();++i) {
            if (i!=top) second=std::max(second,values[i]);
            scores.arr.push_back(JsonVal::make_double(values[i]));
        }
        auto obj=JsonVal::make_object();
        obj.set("finish_reason",JsonVal::make_str("choice"));
        obj.set("choice",JsonVal::make_int(top));
        obj.set("answer",JsonVal::make_str(names[top]));
        obj.set("raw_scores",std::move(scores));
        obj.set("margin",JsonVal::make_double(values[top]-second));
        obj.set("output_tokens",JsonVal::make_int(0));
        return obj;
    }

    JsonVal labels() const {
        JsonVal v=JsonVal::make_array();
        for (const auto& s:names) v.arr.push_back(JsonVal::make_str(s));
        return v;
    }

    struct Header {
        char magic[4]={'P','G','L','1'};
        uint32_t layer_count=0;
        ModelFileId target{};
        uint32_t label_bytes=0, reserved=0;
    };
    static_assert(sizeof(Header)==48);
    std::string encode() const {
        validate();
        std::string meta=labels().dump();
        Header h;
        h.target=identity;
        h.layer_count=uint32_t(layers);
        h.label_bytes=uint32_t(meta.size());
        std::string data(reinterpret_cast<const char*>(&h),sizeof(h));
        data+=meta;
        data.append(reinterpret_cast<const char*>(head.center.data()),head.center.size()*sizeof(float));
        data.append(reinterpret_cast<const char*>(head.weights.data()),head.weights.size()*sizeof(float));
        uint32_t check=crc32c(0,data.data(),data.size());
        data.append(reinterpret_cast<const char*>(&check),sizeof(check));
        return data;
    }

    static LabelModel decode(const std::string& data,ModelFileId target) {
        Header h{};
        uint32_t check=0;
        if (data.size()<sizeof(h)+sizeof(check) || data.size()>max_bytes)
            throw std::invalid_argument("invalid classifier length");
        std::memcpy(&h,data.data(),sizeof(h));
        std::memcpy(&check,data.data()+data.size()-sizeof(check),sizeof(check));
        if (std::memcmp(h.magic,"PGL1",4) || h.reserved!=0 || !valid_layers(int(h.layer_count)) ||
            h.label_bytes>131072 || sizeof(h)+h.label_bytes>data.size()-sizeof(check) ||
            crc32c(0,data.data(),data.size()-sizeof(check))!=check)
            throw std::invalid_argument("incompatible or corrupt classifier");
        if (!(h.target==target)) throw std::invalid_argument("classifier is for a different model file");
        LabelModel m;
        m.identity=h.target;
        m.layers=h.layer_count;
        JsonVal a;
        if (!JsonParser::parse(data.substr(sizeof(h),h.label_bytes),a) || !a.is_array() ||
            a.arr.size()<2 || a.arr.size()>128)
            throw std::invalid_argument("invalid classifier labels");
        for (size_t j=0;j<a.arr.size();++j)
            if (!a.arr[j].is_string() || m.label(a.arr[j].sval)!=int(j))
                throw std::invalid_argument("duplicate or invalid classifier label");
        const size_t bytes=channels*sizeof(float);
        if (sizeof(h)+h.label_bytes+(1+m.names.size())*bytes+sizeof(check)!=data.size())
            throw std::invalid_argument("invalid classifier matrix length");
        const char* p=data.data()+sizeof(h)+h.label_bytes;
        m.head.classes=int(m.names.size());
        m.head.center.resize(channels);
        m.head.weights.resize(m.names.size()*channels);
        std::memcpy(m.head.center.data(),p,bytes);
        std::memcpy(m.head.weights.data(),p+bytes,m.names.size()*bytes);
        m.validate();
        return m;
    }

    static LabelModel load(const std::string& path,ModelFileId id) {
        std::ifstream f(std::filesystem::path(std::u8string(path.begin(),path.end())),std::ios::binary|std::ios::ate);
        auto n=f.tellg();
        if (n<=0 || n>std::streamoff(max_bytes))
            throw std::invalid_argument("cannot read classifier file");
        std::string data(size_t(n),'\0');
        if (!f.seekg(0) || !f.read(data.data(),data.size()) || f.peek()!=std::char_traits<char>::eof())
            throw std::invalid_argument("incomplete classifier file");
        return decode(data,id);
    }

    void save(const std::string& path) const {
        const std::string data=encode();
        const auto out=std::filesystem::path(std::u8string(path.begin(),path.end()));
        auto tmp=out;
        tmp+=L".writing-"+std::to_wstring(GetCurrentProcessId());
        HANDLE file=CreateFileW(tmp.c_str(),GENERIC_WRITE,0,nullptr,CREATE_NEW,FILE_ATTRIBUTE_NORMAL,nullptr);
        if (file==INVALID_HANDLE_VALUE) throw std::runtime_error("cannot create temporary classifier");
        DWORD written=0;
        bool ok=WriteFile(file,data.data(),DWORD(data.size()),&written,nullptr) &&
                written==data.size() && FlushFileBuffers(file);
        ok=CloseHandle(file) && ok;
        // No REPLACE_EXISTING. A race with another writer cannot destroy an existing file.
        if (!ok || !MoveFileExW(tmp.c_str(),out.c_str(),MOVEFILE_WRITE_THROUGH)) {
            DeleteFileW(tmp.c_str());
            throw std::runtime_error("could not save classifier to new path");
        }
    }
};

} // namespace perigee
