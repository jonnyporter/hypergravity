#pragma once
// Perigee-HIP: Zero-dependency RFC-8259 JSON parser & serializer for --stdio protocol & chat templates.

#include <bit>
#ifdef __SSE2__
#include <emmintrin.h>
#endif
#include <cctype>
#include <charconv>
#include <icu.h>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <string>
#include <utility>
#include <vector>

namespace perigee {

struct JsonVal {
    enum Type { JNull, JBool, JInt, JDouble, JString, JArray, JObject };

    Type type = JNull;
    bool bval = false;
    int64_t ival = 0;
    double dval = 0.0;
    std::string sval;
    std::vector<JsonVal> arr;
    std::vector<std::pair<std::string, JsonVal>> obj; // preserves insertion order

    JsonVal() = default;
    static JsonVal make_null() { return JsonVal(); }
    static JsonVal make_bool(bool v) { JsonVal j; j.type = JBool; j.bval = v; return j; }
    static JsonVal make_int(int64_t v) { JsonVal j; j.type = JInt; j.ival = v; j.dval = (double)v; return j; }
    static JsonVal make_double(double v) { JsonVal j; j.type = JDouble; j.dval = v; return j; }
    static JsonVal make_str(std::string v) { JsonVal j; j.type = JString; j.sval = std::move(v); return j; }
    static JsonVal make_array() { JsonVal j; j.type = JArray; return j; }
    static JsonVal make_object() { JsonVal j; j.type = JObject; return j; }

    bool is_null() const { return type == JNull; }
    bool is_bool() const { return type == JBool; }
    bool is_number() const { return type == JInt || type == JDouble; }
    bool is_string() const { return type == JString; }
    bool is_array() const { return type == JArray; }
    bool is_object() const { return type == JObject; }

    bool has(const std::string& k) const {
        if (type != JObject) return false;
        for (const auto& kv : obj) if (kv.first == k) return true;
        return false;
    }

    const JsonVal* get(const std::string& k) const {
        if (type != JObject) return nullptr;
        for (const auto& kv : obj) if (kv.first == k) return &kv.second;
        return nullptr;
    }

    JsonVal* mutable_field(const std::string& k) {
        return const_cast<JsonVal*>(std::as_const(*this).get(k));
    }

    std::string get_str(const std::string& k, const std::string& def = "") const {
        const JsonVal* v = get(k);
        if (!v) return def;
        if (v->type == JString) return v->sval;
        if (v->type == JInt) return std::to_string(v->ival);
        return def;
    }

    int64_t get_i64(const std::string& k, int64_t def = 0) const {
        const JsonVal* v = get(k);
        if (!v) return def;
        if (v->type == JInt) return v->ival;
        if (v->type == JDouble && v->dval >= -0x1p63 && v->dval < 0x1p63)
            return (int64_t)v->dval;
        return def;
    }

    double get_f64(const std::string& k, double def = 0.0) const {
        const JsonVal* v = get(k);
        if (!v) return def;
        if (v->type == JDouble) return v->dval;
        if (v->type == JInt) return (double)v->ival;
        return def;
    }

    bool get_bool(const std::string& k, bool def = false) const {
        const JsonVal* v = get(k);
        if (!v) return def;
        if (v->type == JBool) return v->bval;
        return def;
    }

    void set(const std::string& k, JsonVal v) {
        if (type != JObject) type = JObject;
        for (auto& kv : obj) {
            if (kv.first == k) { kv.second = std::move(v); return; }
        }
        obj.emplace_back(k, std::move(v));
    }

    // Find the next quote, backslash or control byte. UTF-8 validity
    // is checked on the complete order before structural parsing.
    static size_t plain_end(const std::string& s,size_t pos) {
#ifdef __SSE2__
        while (s.size()-pos>=16) {
            __m128i x=_mm_loadu_si128(reinterpret_cast<const __m128i*>(s.data()+pos));
            auto special=_mm_or_si128(_mm_cmpeq_epi8(x,_mm_set1_epi8('"')),
                                      _mm_cmpeq_epi8(x,_mm_set1_epi8('\\')));
            auto control=_mm_cmpeq_epi8(_mm_subs_epu8(x,_mm_set1_epi8(31)),_mm_setzero_si128());
            unsigned mask=_mm_movemask_epi8(_mm_or_si128(special,control));
            if (mask) return pos+std::countr_zero(mask);
            pos+=16;
        }
#endif
        while (pos<s.size() && (unsigned char)s[pos]>=0x20 && s[pos]!='"' && s[pos]!='\\') ++pos;
        return pos;
    }

    static void append_escaped(std::string& out,const std::string& s) {
        for (size_t i=0;i<s.size();) {
            const size_t next=plain_end(s,i);
            out.append(s.data()+i,next-i);
            if (next==s.size()) break;
            const unsigned char c=s[next];
            i=next+1;
            switch (c) {
                case '"':  out += "\\\""; break;
                case '\\': out += "\\\\"; break;
                case '\b': out += "\\b"; break;
                case '\f': out += "\\f"; break;
                case '\n': out += "\\n"; break;
                case '\r': out += "\\r"; break;
                case '\t': out += "\\t"; break;
                default:
                    constexpr char hex[]="0123456789abcdef";
                    out += "\\u00";
                    out.push_back(hex[c>>4]);
                    out.push_back(hex[c&15]);
            }
        }
    }

    static std::string escape_str(const std::string& s) {
        std::string out;
        out.reserve(s.size()+8);
        append_escaped(out,s);
        return out;
    }

    void append_json(std::string& out,bool spaced) const {
        switch (type) {
            case JNull: out+="null"; break;
            case JBool: out+=(bval ? "true" : "false"); break;
            case JInt:
            case JDouble: {
                if (type==JDouble && !std::isfinite(dval)) {out+="null";break;}
                char buf[64];
                auto r=type==JInt ? std::to_chars(buf,buf+sizeof(buf),ival)
                                  : std::to_chars(buf,buf+sizeof(buf),dval);
                out.append(buf,r.ptr);
                break;
            }
            case JString:
                out.push_back('"');
                append_escaped(out,sval);
                out.push_back('"');
                break;
            case JArray:
                out.push_back('[');
                for(size_t i=0;i<arr.size();++i) {
                    if(i) out+=(spaced ? ", " : ",");
                    arr[i].append_json(out,spaced);
                }
                out.push_back(']');
                break;
            case JObject:
                out.push_back('{');
                for(size_t i=0;i<obj.size();++i) {
                    if(i) out+=(spaced ? ", " : ",");
                    out.push_back('"');
                    append_escaped(out,obj[i].first);
                    out+=(spaced ? "\": " : "\":");
                    obj[i].second.append_json(out,spaced);
                }
                out.push_back('}');
                break;
        }
    }

    std::string dump(bool spaced=false) const {
        std::string out;
        append_json(out,spaced);
        return out;
    }
};

class JsonParser {
public:
    static bool parse(const std::string& input, JsonVal& out) {
        // Reject malformed UTF-8 early. Embedded NUL must be escaped.
        for (size_t i = 0; i < input.size();) {
#ifdef __SSE2__
            if (input.size()-i>=16 &&
                !_mm_movemask_epi8(_mm_loadu_si128(reinterpret_cast<const __m128i*>(input.data()+i)))) {
                i+=16;
                continue;
            }
#endif
            UChar32 c;
            U8_NEXT(input.data(),i,input.size(),c);
            if (c < 0) return false;
        }
        JsonParser p(input);
        p.skip_ws();
        if (!p.parse_val(out)) return false;
        p.skip_ws();
        return p.pos_ == p.s_.size();
    }

private:
    explicit JsonParser(const std::string& s) : s_(s), pos_(0) {}
    const std::string& s_;
    size_t pos_;
    unsigned depth_ = 0;

    void skip_ws() {
        while (pos_ < s_.size() && (s_[pos_] == ' ' || s_[pos_] == '\t' || s_[pos_] == '\r' || s_[pos_] == '\n'))
            ++pos_;
    }

    bool parse_val(JsonVal& out) {
        skip_ws();
        if (pos_ >= s_.size()) return false;
        char c = s_[pos_];
        if (c == '"') return parse_string(out);
        if (c == '{' || c == '[') {
            if (depth_ >= 96) return false;
            ++depth_;
            bool ok = c == '{' ? parse_object(out) : parse_array(out);
            --depth_;
            return ok;
        }
        if (c == 't') return parse_lit("true", JsonVal::make_bool(true), out);
        if (c == 'f') return parse_lit("false", JsonVal::make_bool(false), out);
        if (c == 'n') return parse_lit("null", JsonVal::make_null(), out);
        if (c == '-' || (c >= '0' && c <= '9')) return parse_number(out);
        return false;
    }

    bool parse_lit(const char* lit, JsonVal val, JsonVal& out) {
        size_t len = 0;
        while (lit[len]) ++len;
        if (pos_ + len > s_.size() || s_.compare(pos_, len, lit) != 0) return false;
        pos_ += len;
        out = std::move(val);
        return true;
    }

    static void append_utf8(std::string& dst, uint32_t cp) {
        if (cp < 0x80) {
            dst.push_back((char)cp);
        } else if (cp < 0x800) {
            dst.push_back((char)(0xC0 | (cp >> 6)));
            dst.push_back((char)(0x80 | (cp & 0x3F)));
        } else if (cp < 0x10000) {
            dst.push_back((char)(0xE0 | (cp >> 12)));
            dst.push_back((char)(0x80 | ((cp >> 6) & 0x3F)));
            dst.push_back((char)(0x80 | (cp & 0x3F)));
        } else {
            dst.push_back((char)(0xF0 | (cp >> 18)));
            dst.push_back((char)(0x80 | ((cp >> 12) & 0x3F)));
            dst.push_back((char)(0x80 | ((cp >> 6) & 0x3F)));
            dst.push_back((char)(0x80 | (cp & 0x3F)));
        }
    }

    bool parse_hex4(uint32_t& v) {
        if (pos_ + 4 > s_.size()) return false;
        v = 0;
        for (int i = 0; i < 4; ++i) {
            char c = s_[pos_++];
            v <<= 4;
            if (c >= '0' && c <= '9') v |= (uint32_t)(c - '0');
            else if (c >= 'a' && c <= 'f') v |= (uint32_t)(10 + c - 'a');
            else if (c >= 'A' && c <= 'F') v |= (uint32_t)(10 + c - 'A');
            else return false;
        }
        return true;
    }

    bool parse_raw_string(std::string& out) {
        if (pos_ >= s_.size() || s_[pos_] != '"') return false;
        ++pos_;
        out.clear();
        while (pos_ < s_.size()) {
            size_t end=JsonVal::plain_end(s_,pos_);
            if (end==s_.size()) return false;
            out.append(s_.data()+pos_,end-pos_);
            pos_=end;
            char c = s_[pos_++];
            if (c == '"') return true;
            if (c == '\\') {
                if (pos_ >= s_.size()) return false;
                char e = s_[pos_++];
                switch (e) {
                    case '"':  out.push_back('"'); break;
                    case '\\': out.push_back('\\'); break;
                    case '/':  out.push_back('/'); break;
                    case 'b':  out.push_back('\b'); break;
                    case 'f':  out.push_back('\f'); break;
                    case 'n':  out.push_back('\n'); break;
                    case 'r':  out.push_back('\r'); break;
                    case 't':  out.push_back('\t'); break;
                    case 'u': {
                        uint32_t cp = 0;
                        if (!parse_hex4(cp)) return false;
                        if (cp >= 0xD800 && cp <= 0xDBFF && pos_ + 2 <= s_.size() &&
                            s_[pos_] == '\\' && s_[pos_ + 1] == 'u') {
                            pos_ += 2;
                            uint32_t lo = 0;
                            if (!parse_hex4(lo)) return false;
                            if (lo >= 0xDC00 && lo <= 0xDFFF) {
                                cp = 0x10000 + (((cp - 0xD800) << 10) | (lo - 0xDC00));
                            }
                        }
                        if (cp >= 0xd800 && cp <= 0xdfff) return false;
                        append_utf8(out, cp);
                        break;
                    }
                    default: return false;
                }
            } else return false; // unescaped control byte
        }
        return false;
    }

    bool parse_string(JsonVal& out) {
        std::string str;
        if (!parse_raw_string(str)) return false;
        out = JsonVal::make_str(std::move(str));
        return true;
    }

    bool parse_number(JsonVal& out) {
        size_t start = pos_;
        if (s_[pos_] == '-') ++pos_;
        auto digits = [&]() {
            size_t at = pos_;
            while (pos_ < s_.size() && s_[pos_] >= '0' && s_[pos_] <= '9') ++pos_;
            return pos_ > at;
        };
        if (pos_ < s_.size() && s_[pos_] == '0') ++pos_;
        else if (!digits()) return false;
        bool real = false;
        if (pos_ < s_.size() && s_[pos_] == '.') {
            ++pos_;
            if (!digits()) return false;
            real = true;
        }
        if (pos_ < s_.size() && (s_[pos_] == 'e' || s_[pos_] == 'E')) {
            ++pos_;
            if (pos_ < s_.size() && (s_[pos_] == '+' || s_[pos_] == '-')) ++pos_;
            if (!digits()) return false;
            real = true;
        }
        const auto* a = s_.data()+start;
        const auto* b = s_.data()+pos_;
        if (real) {
            double v;
            auto r = std::from_chars(a,b,v);
            if (r.ec != std::errc{} || r.ptr != b || !std::isfinite(v)) return false;
            out = JsonVal::make_double(v);
        } else {
            int64_t v;
            auto r = std::from_chars(a,b,v);
            if (r.ec != std::errc{} || r.ptr != b) return false;
            out = JsonVal::make_int(v);
        }
        return true;
    }

    bool parse_array(JsonVal& out) {
        ++pos_; // '['
        out = JsonVal::make_array();
        skip_ws();
        if (pos_ < s_.size() && s_[pos_] == ']') { ++pos_; return true; }
        while (pos_ < s_.size()) {
            if (!parse_val(out.arr.emplace_back())) return false;
            skip_ws();
            if (pos_ >= s_.size()) return false;
            if (s_[pos_] == ']') { ++pos_; return true; }
            if (s_[pos_] != ',') return false;
            ++pos_;
        }
        return false;
    }

    bool parse_object(JsonVal& out) {
        ++pos_; // '{'
        out = JsonVal::make_object();
        skip_ws();
        if (pos_ < s_.size() && s_[pos_] == '}') { ++pos_; return true; }
        while (pos_ < s_.size()) {
            skip_ws();
            std::string key;
            if (!parse_raw_string(key)) return false;
            skip_ws();
            if (pos_ >= s_.size() || s_[pos_] != ':') return false;
            ++pos_;
            JsonVal val;
            if (!parse_val(val)) return false;
            out.set(key, std::move(val));
            skip_ws();
            if (pos_ >= s_.size()) return false;
            if (s_[pos_] == '}') { ++pos_; return true; }
            if (s_[pos_] != ',') return false;
            ++pos_;
        }
        return false;
    }
};

} // namespace perigee
