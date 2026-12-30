#pragma once
// Perigee-HIP: Muse byte-level BPE tokenizer loaded directly from GGUF.

#include "gguf.hpp"
#include "json.hpp"
#include "muse_tools.hpp"
#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <limits>
#include <queue>
#include <string_view>
#include <tuple>
#include <icu.h>
#pragma comment(lib, "icu.lib")
#include <string>
#include <unordered_map>
#include <vector>

namespace perigee {

class BpeTokenizer {
public:
    int32_t bos_id = 200000;
    int32_t eos_id = 200001;
    int32_t eot_id = 200008;
    int32_t eom_id = 200007;
    int32_t pad_id = 200018;
    int32_t mask_id = 201818;

    bool load(const GgufFile& gf) {
        if (!gf.has_kv("tokenizer.ggml.tokens")) {
            fprintf(stderr, "BpeTokenizer: missing tokenizer.ggml.tokens\n");
            return false;
        }
        vocab_ = gf.kv("tokenizer.ggml.tokens").arr_str;
        bos_id = gf.get_i32("tokenizer.ggml.bos_token_id", 200000);
        eos_id = gf.get_i32("tokenizer.ggml.eos_token_id", 200001);
        eot_id = gf.get_i32("tokenizer.ggml.eot_token_id", 200008);
        pad_id = gf.get_i32("tokenizer.ggml.padding_token_id", 200018);

        // Muse text tokens are ordered by BPE rank. Keep raw bytes on
        // both sides of the lookup and exclude control tokens from BPE.
        init_byte_tables();
        token_to_id_.clear();
        token_to_id_.reserve(vocab_.size());
        special_tokens_.clear();
        const auto* types = gf.has_kv("tokenizer.ggml.token_type")
            ? &gf.kv("tokenizer.ggml.token_type").arr_i64 : nullptr;
        max_piece_ = 0;
        max_special_ = 0;
        for (size_t i = 0; i < vocab_.size(); ++i) {
            auto& token = vocab_[i];
            if (token == "<|eom|>") eom_id = static_cast<int32_t>(i);
            if ((types && i < types->size() && (*types)[i] == 3) ||
                (token.starts_with("<|") && token.ends_with("|>"))) {
                if (!token.empty()) {
                    special_tokens_.emplace(token, static_cast<int32_t>(i));
                    max_special_ = std::max(max_special_, token.size());
                }
            } else {
                token = unicode_to_bytes(token);
                token_to_id_.emplace(token, static_cast<int32_t>(i));
                max_piece_ = std::max(max_piece_, token.size());
            }
        }
        for (int b = 0; b < 256; ++b) {
            auto it = token_to_id_.find(std::string(1,(char)b));
            if (it == token_to_id_.end()) return false;
            byte_id_[b] = it->second;
        }
        return true;
    }

    size_t vocab_size() const { return vocab_.size(); }

    bool is_eog(int32_t id) const {
        return id == eos_id || id == eot_id;
    }

    std::string decode_token(int32_t id) const {
        if (id < 0 || static_cast<size_t>(id) >= vocab_.size()) return "";
        return vocab_[id];
    }

    std::string decode(const std::vector<int32_t>& ids, bool skip_special = false) const {
        std::string out;
        for (int32_t id : ids) {
            if (id < 0 || static_cast<size_t>(id) >= vocab_.size()) continue;
            const std::string& tok = vocab_[id];
            if (skip_special && tok.size() >= 4 && tok[0] == '<' && tok[1] == '|') continue;
            out += decode_token(id);
        }
        return out;
    }

    // Format a single-turn user prompt with Muse Glimmer 1.5 chat template (exact match to GGUF template)
    static std::string replace_all(std::string s, const std::string& from, const std::string& to) {
        auto pos = s.find(from);
        if (pos == std::string::npos) return s;
        std::string result;
        result.reserve(s.size());
        size_t start = 0;
        do {
            result.append(s,start,pos-start);
            result += to;
            start = pos+from.size();
            pos = s.find(from,start);
        } while (pos != std::string::npos);
        result.append(s,start,std::string::npos);
        return result;
    }

    static std::string escape_content(const std::string& s) {
        std::string r = replace_all(s, "<|", "< |");
        r = replace_all(r, "<image>", "< image>");
        r = replace_all(r, "<video>", "< video>");
        return r;
    }

    std::string format_muse_prompt(const std::string& user_msg,
                                   const std::string& reasoning_effort = "medium",
                                   const std::string& current_date = "2026-12-28",
                                   const JsonVal* tools = nullptr,
                                   bool add_generation_prompt = true,
                                     const JsonVal* response_format = nullptr,
                                     bool names_only = false) const {
        JsonVal msgs = JsonVal::make_array();
        JsonVal u = JsonVal::make_object();
        u.set("role", JsonVal::make_str("user"));
        u.set("content", JsonVal::make_str(user_msg));
        msgs.arr.push_back(std::move(u));
        return format_muse_messages(msgs, tools, reasoning_effort, current_date, add_generation_prompt, response_format, names_only);
    }

    // Full multi-turn + tools Muse-Glimmer 1.5 chat template renderer (exact match to GGUF tokenizer.chat_template!)
    std::string format_muse_messages(const JsonVal& messages,
                                     const JsonVal* tools = nullptr,
                                     const std::string& reasoning_effort = "medium",
                                     const std::string& current_date = "2026-12-28",
                                     bool add_generation_prompt = true,
                                     const JsonVal* response_format = nullptr,
                                     bool names_only = false) const {
        int strength = 32;
        if (reasoning_effort == "low") strength = 8;
        else if (reasoning_effort == "medium") strength = 32;
        else if (reasoning_effort == "high") strength = 256;
        else if (reasoning_effort == "xhigh") strength = 512;

        auto esc = escape_content;
        auto esc_header = [&](const std::string& s) {
            std::string r = esc(s);
            for (char& c : r) if (c == '\r' || c == '\n') c = ' ';
            return r;
        };

        auto esc_attr = [&](const std::string& s) {
            std::string r = esc_header(s);
            r = replace_all(r, "&", "&amp;");
            r = replace_all(r, "\"", "&quot;");
            r = replace_all(r, "'", "&#39;");
            r = replace_all(r, "<", "&lt;");
            r = replace_all(r, ">", "&gt;");
            return r;
        };

        auto render_content = [&](const JsonVal* content) -> std::string {
            if (!content || content->is_null()) return "";
            if (content->is_string()) return esc(content->sval);
            if (content->is_array()) {
                std::string r;
                for (const auto& part : content->arr) {
                    if (!part.is_object()) continue;
                    std::string pt = part.get_str("type");
                    if (pt == "text" || pt == "input_text" || pt == "output_text") {
                        r += esc(part.get_str("text"));
                    } else if (pt == "image" || pt == "input_image" || pt == "image_url") {
                        r += "<|patch|>";
                    } else if (pt == "video" || pt == "input_video" || pt == "video_url") {
                        r += "<|video|>";
                    }
                }
                return r;
            }
            return esc(content->dump());
        };

        auto render_atem = [&](const JsonVal& tc) -> std::string {
            const JsonVal* fn = tc.get("function");
            std::string fname = fn ? fn->get_str("name") : tc.get_str("name");
            const JsonVal* args_v = fn ? fn->get("arguments") : tc.get("arguments");
            JsonVal parsed_args;
            if (args_v && args_v->is_string()) {
                JsonParser::parse(args_v->sval, parsed_args);
                args_v = &parsed_args;
            }
            std::string out = "<atem:function_calls>\n<atem:invoke name=\"" + esc_attr(fname) + "\">\n";
            if (args_v && args_v->is_object()) {
                for (const auto& kv : args_v->obj) {
                    out += "<atem:parameter name=\"" + esc_attr(kv.first) + "\">";
                    const auto& v = kv.second;
                    if (v.is_bool()) out += (v.bval ? "true" : "false");
                    else if (v.is_null()) out += "null";
                    else if (v.is_object() || v.is_array()) out += esc(v.dump(true));
                    else if (v.is_string()) out += esc(v.sval);
                    else out += esc(v.dump());
                    out += "</atem:parameter>\n";
                }
            }
            out += "</atem:invoke>\n</atem:function_calls>";
            return out;
        };

        const bool has_tools = (tools && tools->is_array() && !tools->arr.empty());

        std::string instructions;
        size_t rest_start = 0;
        if (messages.is_array() && !messages.arr.empty()) {
            std::string r0 = messages.arr[0].get_str("role");
            if (r0 == "system" || r0 == "developer") {
                instructions = render_content(messages.arr[0].get("content"));
                instructions = replace_all(instructions, "Reasoning effort", "Reasoning strength");
                instructions = replace_all(instructions, "Reasoning Effort", "Reasoning Strength");
                instructions = replace_all(instructions, "reasoning effort", "reasoning strength");
                instructions = replace_all(instructions, "REASONING EFFORT", "REASONING STRENGTH");
                rest_start = 1;
            }
        }

        std::vector<std::string> sys_parts;
        sys_parts.push_back("You are an open source large language model trained by Meta Superintelligence Labs");
        sys_parts.push_back("Knowledge cutoff: 2026-02-28.");
        if (!current_date.empty()) sys_parts.push_back("Current date: " + current_date + ".");
        if (!instructions.empty()) sys_parts.push_back(instructions);

        MuseTools catalog(tools,names_only);
        if (has_tools) {
            std::string td;
            td += "In this environment you have access to a set of tools you can use to answer the user's question.\n\n";
            td += "You can invoke a function by writing a \"<atem:function_calls>\" block like the following:\n";
            td += "<atem:function_calls>\n<atem:invoke name=\"$FUNCTION_NAME\">\n<atem:parameter name=\"$PARAMETER_NAME\">$PARAMETER_VALUE</atem:parameter>\n...\n</atem:invoke>\n</atem:function_calls>\n\n";
            td += "String and scalar parameters should be specified as is, while lists and objects should use JSON format. Note that spaces for string values are not stripped. The output is not expected to be valid XML and is parsed with regular expressions.\n";
            td += "Here are the functions available in JSONSchema format:\n";
            auto quote = [&](const std::string& value) { return esc(JsonVal::make_str(value).dump()); };
            std::string meta, fns;
            for (const auto& ns : catalog.groups) {
                meta += "\n{\"name\": " + quote(ns.name) + ", \"description\": " + quote(ns.description);
                meta += ns.deferred ? ", \"has_deferred_functions\": true}" : "}";
            }
            for (const auto& f : catalog.functions) {
                auto desc = f.definition->get_str("description");
                fns += "\n{\"name\": " + quote(f.name) + ", \"description\": ";
                if (f.deferred) {
                    desc = (names_only ? "" : desc+" ") + "[deferred: use tool_search to load full schema]";
                    fns += quote(desc) + ", \"defer_loading\": true}";
                    continue;
                }
                const JsonVal* params = f.definition->get("parameters");
                std::string pstr;
                if (!params || !params->is_object() || params->obj.empty()) {
                    pstr = "{\"type\": \"object\", \"properties\": {}, \"additionalProperties\": false}";
                } else {
                    pstr = params->dump(true);
                    if (!params->has("additionalProperties")) {
                        pstr.pop_back();
                        pstr += ", \"additionalProperties\": false}";
                    }
                }
                fns += quote(desc) + ", \"parameters\": " + esc(pstr) + "}";
            }
            td += "// Tool metadata" + meta + "\n// Function schemas" + fns + "\n\n";
            td += "Here are examples of how to call functions in the tool set. To make parallel tool calls, emit each call as its own message (one tool call per message) in consecutive messages, as shown below:\n";
            td += "(If the tool namespace is not specified, invoke the function directly as `example_function_name_1` rather than `example_tool_name_1.example_function_name_1`)\n\n";
            td += "to=example_tool_name_1.example_function_name_1\n\n";
            td += "<atem:function_calls>\n<atem:invoke name=\"example_tool_name_1.example_function_name_1\">\n";
            td += "<atem:parameter name=\"example_parameter_1\">value_1</atem:parameter>\n";
            td += "</atem:invoke>\n</atem:function_calls>\n\n";
            td += "to=example_tool_name_2.example_function_name_2\n\n";
            td += "<atem:function_calls>\n<atem:invoke name=\"example_tool_name_2.example_function_name_2\">\n";
            td += "<atem:parameter name=\"example_parameter_2\">This is the value for the second parameter\nthat can span\n\"multiple\" lines\n</atem:parameter>\n";
            td += "<atem:parameter name=\"example_parameter_3\">value_3</atem:parameter>\n";
            td += "</atem:invoke>\n</atem:function_calls>\n\n";
            td += "Tool Use Constraints:\n";
            td += "You can only invoke one tool call in a single message. To invoke multiple tools in parallel, emit them across separate messages in the same assistant turn, one per message.";
            sys_parts.push_back(td);
        }

        // The model template supplies a schema instruction. This is not
        // constrained decoding. Callers should still validate the response.
        if (response_format && response_format->get_str("type")=="json_schema") {
            const auto* spec=response_format->get("json_schema");
            const auto* schema=spec ? spec->get("schema") : nullptr;
            if (schema && schema->is_object())
                sys_parts.push_back("In your final response to the user's latest message the output must adhere to the following json schema: " + esc(schema->dump(true)));
        }

        // Add reasoning strength unless caller already specified it in instructions
        std::string instr_lo = instructions;
        for (char& c : instr_lo) if (c >= 'A' && c <= 'Z') c = (char)(c - 'A' + 'a');
        if (instr_lo.find("reasoning strength:") == std::string::npos) {
            sys_parts.push_back("Reasoning strength: " + std::to_string(strength) + ".");
        }

        // Valid recipients block (exact GGUF template match!)
        {
            std::string vr = "Use the appropriate recipient for each message:\n\n";
            vr += "- \"self\": private reasoning and tool planning.\n";
            vr += "- \"commentary\": user-visible intermediate updates while the assistant will continue working, including messages sent to the user before or between tool calls.\n";
            std::string rlist = "\"self\", \"commentary\"";
            if (has_tools) {
                vr += "- \"tool\" or \"[tool name]\": the name of the tool to call.\n";
                for (const auto& rec : catalog.recipients) rlist += ", \"" + esc_header(rec) + "\"";
            }
            vr += "- \"user\": messages that end the assistant turn, such as a completed response or clarification question that waits for the user's reply; do not use for pre-tool updates or partial responses.\n";
            vr += "\n# Valid recipients: " + rlist + ", \"user\".";
            sys_parts.push_back(vr);
        }

        std::string p = "<|begin_of_text|><|start|>system<|message|>";
        for (size_t i = 0; i < sys_parts.size(); ++i) {
            if (i > 0) p += "\n\n";
            p += sys_parts[i];
        }
        p += "<|eot|>";

        if (messages.is_array()) {
            for (size_t idx = rest_start; idx < messages.arr.size(); ++idx) {
                const auto& m = messages.arr[idx];
                std::string role = m.get_str("role");
                bool next_same = (idx + 1 < messages.arr.size() && messages.arr[idx + 1].get_str("role") == role);
                std::string end_tok = next_same ? "<|eom|>" : "<|eot|>";

                if (role == "system" || role == "developer") {
                    p += "<|start|>" + role + "<|message|>" + render_content(m.get("content")) + "<|eot|>";
                } else if (role == "user") {
                    p += "<|start|>user<|message|>";
                    if (m.get_bool("render_timestamp")) {
                        auto ts=m.get_str("timestamp");
                        if (!ts.empty()) p += "[" + esc_header(ts) + "] ";
                    }
                    p += render_content(m.get("content")) + "<|eot|>";
                } else if (role == "tool") {
                    std::string tname = m.get_str("name");
                    if (tname.empty()) {
                        std::string tcid = m.get_str("tool_call_id");
                        for (const auto& prev : messages.arr) {
                            const JsonVal* tcs = prev.get("tool_calls");
                            if (tcs && tcs->is_array()) {
                                for (const auto& tc : tcs->arr) {
                                    if (!tcid.empty() && tc.get_str("id") == tcid) {
                                        const JsonVal* fn = tc.get("function");
                                        tname = fn ? fn->get_str("name") : tc.get_str("name");
                                    }
                                }
                            }
                        }
                        if (tname.empty()) tname = tcid.empty() ? "tool" : tcid;
                    }
                    p += "<|start|>tool " + esc_header(tname) + "<|message|><tool_output name=\"" + esc_attr(tname) + "\">\n";
                    p += render_content(m.get("content")) + "\n</tool_output><|eot|>";
                } else if (role == "assistant") {
                    std::string reasoning = m.get_str("reasoning_content");
                    if (reasoning.empty()) reasoning = m.get_str("reasoning");
                    if (!reasoning.empty()) {
                        p += "<|start|>assistant to=self<|message|>" + esc(reasoning) + "<|eom|>";
                    }
                    std::string body = render_content(m.get("content"));
                    const JsonVal* tcs = m.get("tool_calls");
                    if (tcs && tcs->is_array() && !tcs->arr.empty()) {
                        if (!body.empty()) {
                            p += "<|start|>assistant to=commentary<|message|>" + body + "<|eom|>";
                        }
                        for (size_t j = 0; j < tcs->arr.size(); ++j) {
                            const auto& tc = tcs->arr[j];
                            const JsonVal* fn = tc.get("function");
                            std::string fname = fn ? fn->get_str("name") : tc.get_str("name");
                            p += "<|start|>assistant to=" + esc_header(fname) + "<|message|>";
                            p += render_atem(tc);
                            p += (j + 1 == tcs->arr.size()) ? end_tok : "<|eom|>";
                        }
                    } else if (!body.empty() || reasoning.empty()) {
                        std::string rec = m.get_str("recipient", "user");
                        if (rec.empty()) rec = "user";
                        bool end_turn = rec == "user" ||
                            (rec != "self" && rec != "commentary" && m.get_bool("end_turn"));
                        p += "<|start|>assistant to=" + esc_header(rec) + "<|message|>" + body + (end_turn ? "<|eot|>" : "<|eom|>");
                    }
                }
            }
        }
        if (add_generation_prompt) p += "<|start|>assistant";
        return p;
    }

    struct ChatCache {
        std::string text;
        std::vector<int32_t> ids;
        struct Boundary { size_t bytes, tokens; };
        std::vector<Boundary> boundaries;
    };

    std::vector<int32_t> encode(const std::string& text, bool add_bos = false, bool parse_special = true) const {
        std::vector<int32_t> out;
        if (add_bos) out.push_back(bos_id);
        out.reserve(out.size()+text.size()/3);
        encode_from(text,0,parse_special,out,nullptr);
        return out;
    }

    // A BPE merge can cross an arbitrary byte or token boundary. Reuse only
    // complete, unchanged chunks separated by a known chat control or a
    // newline followed by an ASCII letter or digit. Keep the next byte in
    // the comparison so an edit at the boundary re-evaluates the split.
    const std::vector<int32_t>& encode_chat(std::string text, ChatCache& cache) const {
        auto shared = (size_t)(std::mismatch(text.begin(),text.end(),
                         cache.text.begin(),cache.text.end()).first - text.begin());
        if (shared==text.size() && shared==cache.text.size()) return cache.ids;
        auto& cuts = cache.boundaries;
        while (!cuts.empty() && cuts.back().bytes>=shared) cuts.pop_back();
        size_t begin=cuts.empty() ? 0 : cuts.back().bytes;
        cache.ids.resize(cuts.empty() ? 0 : cuts.back().tokens);
        cache.ids.reserve(text.size()/3);
        cache.text=std::move(text);
        encode_from(cache.text,begin,true,cache.ids,&cache);
        return cache.ids;
    }

private:
    void encode_from(std::string_view input, size_t begin, bool parse_special,
                     std::vector<int32_t>& out, ChatCache* cache) const {
        auto checkpoint = [&](size_t i) {
            if (cache) cache->boundaries.push_back({i,out.size()});
        };
        auto segment = [&](size_t end) {
            // Bound the temporary Unicode classification array for large
            // documents, even on the first request.
            constexpr size_t block=16384;
            while (end-begin>block) {
                auto pos=input.substr(begin,end-begin).find('\n',block);
                while (pos!=input.npos && begin+pos+1<end) {
                    char c=input[begin+pos+1];
                    if ((c>='a' && c<='z') || (c>='A' && c<='Z') || (c>='0' && c<='9')) break;
                    pos=input.substr(begin,end-begin).find('\n',pos+1);
                }
                if (pos==input.npos || begin+pos+1>=end) break;
                encode_segment(input.substr(begin,pos+1),out);
                begin+=pos+1;
                checkpoint(begin);
            }
            encode_segment(input.substr(begin,end-begin),out);
        };
        if (parse_special) {
            size_t pos = begin;
            while ((pos = input.find("<|",pos)) != input.npos) {
                auto rest=input.substr(pos,max_special_);
                size_t end=rest.find("|>",2);
                if (end!=rest.npos) {
                    auto it=special_tokens_.find(rest.substr(0,end+2));
                    if (it!=special_tokens_.end()) {
                        segment(pos);
                        out.push_back(it->second);
                        pos+=end+2;
                        begin=pos;
                        checkpoint(begin);
                        continue;
                    }
                }
                pos+=2;
            }
        }
        segment(input.size());
    }

    static std::string utf8_encode_cp(uint32_t cp) {
        std::string s;
        if (cp < 0x80) {
            s.push_back(static_cast<char>(cp));
        } else if (cp < 0x800) {
            s.push_back(static_cast<char>(0xC0 | (cp >> 6)));
            s.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
        } else {
            s.push_back(static_cast<char>(0xE0 | (cp >> 12)));
            s.push_back(static_cast<char>(0x80 | ((cp >> 6) & 0x3F)));
            s.push_back(static_cast<char>(0x80 | (cp & 0x3F)));
        }
        return s;
    }

    void init_byte_tables() {
        bool direct[256] = {};
        for (int b = 33; b <= 126; ++b) direct[b] = true;
        for (int b = 161; b <= 172; ++b) direct[b] = true;
        for (int b = 174; b <= 255; ++b) direct[b] = true;

        int extra = 256;
        unicode_to_byte_.clear();
        for (int b = 0; b < 256; ++b) {
            uint32_t cp = direct[b] ? static_cast<uint32_t>(b) : static_cast<uint32_t>(extra++);
            std::string u = utf8_encode_cp(cp);
            byte_to_unicode_[b] = u;
            unicode_to_byte_[u] = static_cast<uint8_t>(b);
        }
    }

    std::string unicode_to_bytes(const std::string& s) const {
        std::string out;
        out.reserve(s.size());
        size_t i = 0;
        while (i < s.size()) {
            uint8_t c = static_cast<uint8_t>(s[i]);
            size_t len = 1;
            if ((c & 0xE0) == 0xC0) len = 2;
            else if ((c & 0xF0) == 0xE0) len = 3;
            else if ((c & 0xF8) == 0xF0) len = 4;
            if (i + len > s.size()) len = 1;
            std::string ch = s.substr(i, len);
            auto it = unicode_to_byte_.find(ch);
            if (it != unicode_to_byte_.end()) out.push_back(static_cast<char>(it->second));
            else out += ch;
            i += len;
        }
        return out;
    }

    // Inkling2 splits words at case transitions, keeps contractions and
    // groups up to three digits. Classify Unicode once using Windows ICU.
    enum CharClass : unsigned {
        Upper = 1, Lower = 2, Mark = 4, Number = 8, White = 16, Newline = 32,
        Letter = Upper | Lower, Word = Letter | Mark
    };
    struct Character { size_t pos; unsigned kind; };
    static unsigned classify(UChar32 cp) {
        if (cp < 128) {
            if (cp >= 'A' && cp <= 'Z') return Upper;
            if (cp >= 'a' && cp <= 'z') return Lower;
            if (cp >= '0' && cp <= '9') return Number;
            if (cp == '\r' || cp == '\n') return White | Newline;
            return cp == ' ' || (cp >= 9 && cp <= 13) ? White : 0;
        }
        switch (u_charType(cp)) {
            case U_UPPERCASE_LETTER: case U_TITLECASE_LETTER: return Upper;
            case U_LOWERCASE_LETTER: return Lower;
            case U_MODIFIER_LETTER: case U_OTHER_LETTER: return Letter;
            case U_NON_SPACING_MARK: case U_ENCLOSING_MARK:
            case U_COMBINING_SPACING_MARK: return Mark;
            case U_DECIMAL_DIGIT_NUMBER: case U_LETTER_NUMBER:
            case U_OTHER_NUMBER: return Number;
            default: return u_isUWhiteSpace(cp) ? White : 0;
        }
    }

    static size_t contraction(std::string_view tail) {
        if (tail.size() < 2 || tail[0] != '\'') return 0;
        int first = tail[1] | 32;
        if (first == 's' || first == 't' || first == 'm' || first == 'd') return 2;
        if (tail.size() < 3) return 0;
        int second = tail[2] | 32;
        return ((first == 'r' || first == 'v') && second == 'e') ||
               (first == 'l' && second == 'l') ? 3 : 0;
    }

    void encode_segment(std::string_view seg, std::vector<int32_t>& out) const {
        if (seg.empty()) return;
        std::vector<Character> chars;
        chars.reserve(seg.size() + 1);
        for (size_t end = 0; end < seg.size();) {
            size_t start = end;
            UChar32 cp;
            U8_NEXT(seg.data(), end, seg.size(), cp);
            chars.push_back({start, classify(cp)});
        }
        const size_t n = chars.size();
        chars.push_back({seg.size(), 0});
        for (size_t i = 0; i < n;) {
            const size_t start = chars[i].pos;
            const unsigned kind = chars[i].kind;
            size_t word = (!(kind & (Letter | Number | Newline)) &&
                           (chars[i+1].kind & Word)) ? i+1 : i;
            if (chars[word].kind & Word) {
                i = word;
                while (chars[i].kind & (Upper | Mark)) ++i;
                while (chars[i].kind & (Lower | Mark)) ++i;
                i += contraction(seg.substr(chars[i].pos));
            } else if (kind & Number) {
                size_t stop = i + 3;
                do { ++i; } while (i < stop && (chars[i].kind & Number));
            } else if (!(kind & White) ||
                       (seg[start] == ' ' && i+1 < n &&
                        !(chars[i+1].kind & (White | Letter | Number)))) {
                if (seg[start] == ' ') ++i;
                while (i < n && !(chars[i].kind & (White | Letter | Number))) ++i;
                while (i < n && ((chars[i].kind & Newline) || seg[chars[i].pos] == '/')) ++i;
            } else {
                size_t line = 0, begin = i;
                do {
                    if (chars[i].kind & Newline) line = i+1;
                    ++i;
                } while (chars[i].kind & White);
                if (line) i = line;
                else if (i != n && i > begin+1) --i;
            }
            bpe_word(seg.substr(start, chars[i].pos - start), out);
        }
    }

    // Merging updates only two neighboring pairs. Heap order breaks ties
    // left to right, and the end offset invalidates stale pairs in O(1).
    void bpe_word(std::string_view word, std::vector<int32_t>& out) const {
        const size_t n = word.size();
        if (n == 1) {
            out.push_back(byte_id_[(unsigned char)word[0]]);
            return;
        }
        if (n <= max_piece_) {
            auto it = token_to_id_.find(word);
            if (it != token_to_id_.end()) {
                out.push_back(it->second);
                return;
            }
        }
        struct Node { size_t prev, next; int32_t id; };
        std::vector<Node> nodes(n);
        for (size_t i = 0; i < n; ++i)
            nodes[i] = {i ? i-1 : n, i+1, byte_id_[(unsigned char)word[i]]};
        using Pair = std::tuple<int32_t, size_t, size_t>;
        std::priority_queue<Pair, std::vector<Pair>, std::greater<Pair>> queue;
        auto enqueue = [&](size_t i) {
            if (i == n || nodes[i].next == n) return;
            size_t end = nodes[nodes[i].next].next;
            if (end-i > max_piece_) return;
            auto it = token_to_id_.find(word.substr(i, end-i));
            if (it != token_to_id_.end()) queue.emplace(it->second, i, end);
        };
        for (size_t i = 0; i+1 < n; ++i) enqueue(i);
        while (!queue.empty()) {
            auto [rank, i, end] = queue.top();
            queue.pop();
            size_t j = nodes[i].next;
            if (j == n || nodes[j].next != end) continue;
            nodes[i].id = rank;
            nodes[i].next = end;
            nodes[j].next = n;
            if (end != n) nodes[end].prev = i;
            enqueue(nodes[i].prev);
            enqueue(i);
        }
        for (size_t i = 0; i < n; i = nodes[i].next) out.push_back(nodes[i].id);
    }

    struct TransparentHash {
        using is_transparent = void;
        size_t operator()(std::string_view s) const noexcept {
            return std::hash<std::string_view>{}(s);
        }
    };
    std::vector<std::string> vocab_;
    std::unordered_map<std::string,int32_t,TransparentHash,std::equal_to<>>
        token_to_id_, special_tokens_;
    int32_t byte_id_[256]{};
    size_t max_piece_ = 0, max_special_ = 0;
    std::string byte_to_unicode_[256];
    std::unordered_map<std::string, uint8_t> unicode_to_byte_;
};

} // namespace perigee
