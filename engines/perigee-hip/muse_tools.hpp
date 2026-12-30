#pragma once
#include "json.hpp"
#include <algorithm>
#include <string>
#include <vector>

namespace perigee {

// Share function resolution between the template renderer and the output
// parser. Namespace names qualify their members, never the namespace itself.
struct MuseTools {
    struct Group { std::string name, description; bool deferred; };
    struct Function { std::string name; const JsonVal* definition; bool deferred; };
    std::vector<Group> groups;
    std::vector<Function> functions;
    std::vector<std::string> recipients;

    static const JsonVal& definition(const JsonVal& tool) {
        auto* fn = tool.get("function");
        return fn ? *fn : tool;
    }

    explicit MuseTools(const JsonVal* tools, bool names_only=false) {
        if (!tools || !tools->is_array()) return;
        bool loose=false;
        for (const auto& tool : tools->arr) {
            const auto name = tool.get_str("name");
            if (tool.get_str("type")!="namespace") {
                const auto& fn = definition(tool);
                const auto short_name = fn.get_str("name");
                if (!loose) {
                    groups.push_back({"","",false});
                    recipients.push_back("[func_name] (e.g., " + short_name + ")");
                    loose = true;
                }
                functions.push_back({short_name,&fn,fn.get_bool("defer_loading")});
                continue;
            }
            const bool deferred = tool.get_bool("defer_loading");
            auto desc = tool.get_str("description");
            if (deferred) {
                desc = names_only ? "[deferred: use tool_search to load descriptions and schemas]"
                    : (desc.empty() ? "" : desc+" ") + "[deferred: use tool_search to discover functions]";
            }
            groups.push_back({name,std::move(desc),deferred});
            recipients.push_back(name+".*");
            auto* members = tool.get("tools");
            if (!members || !members->is_array()) continue;
            // A deferred namespace can explicitly expose individual members
            // when it contains both eager and deferred definitions.
            bool mixed = false;
            for (const auto& m : members->arr) mixed |= definition(m).get_bool("defer_loading",true);
            for (const auto& m : members->arr) {
                const auto& fn = definition(m);
                const bool eager = mixed && !fn.get_bool("defer_loading",true);
                if (!deferred || eager || names_only)
                    functions.push_back({name+"."+fn.get_str("name"),&fn,
                                         deferred ? !eager : fn.get_bool("defer_loading")});
            }
        }
        std::sort(recipients.begin(),recipients.end());
        recipients.erase(std::unique(recipients.begin(),recipients.end()),recipients.end());
    }

    const JsonVal* find(const std::string& name) const {
        for (const auto& fn : functions) if (fn.name == name) return fn.definition;
        return nullptr;
    }
};

} // namespace perigee
