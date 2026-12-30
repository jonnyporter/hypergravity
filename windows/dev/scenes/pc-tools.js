// The tools pages of the picture book, from ParityBookTests.swift.
const project = "/example/Harbor";
const everywhere = { local: true, claude: true, codex: true, antigravity: true };

const servers = [
  {
    id: "harbor-db", name: "Harbor Postgres Inspector", transport: "stdio", enabled: true, state: "ready", line: "Ready · 4 tools", command: "uvx",
    args: ["mcp-postgres", "readonly"], env_keys: ["HARBOR_DB_URL"], auth_kind: "env", has_secret: true, scope: "project", projects: [project], timeout_seconds: 30, tool_count: 4,
    process: { pid: 51904, rss: 64_200_000, started_at: "2026-12-28T16:00:00Z" }, agent_support: everywhere,
    tools: [
      { name: "list_tables", description: "Lists database schemas, tables, and approximate row counts.", mode: "allow", enabled: true, annotations: { read_only_hint: true } },
      { name: "query_shipments", description: "Runs a read-only SQL query against shipment and cutoff schedules.", mode: "ask", enabled: true, annotations: { read_only_hint: true } },
      { name: "explain_plan", description: "Returns the execution plan for a candidate query without mutating rows.", mode: "allow", enabled: true, annotations: { read_only_hint: true } },
      { name: "reset_staging_seed", description: "Resets local staging shipment rows back to baseline fixtures.", mode: "blocked", enabled: true },
    ],
  },
  {
    id: "carrier-rates", name: "Carrier Rates API", transport: "http", enabled: true, state: "ready", line: "Ready · 3 tools", url: "https://rates.harbor.example.org/mcp",
    header_name: "Authorization", auth_kind: "header", has_secret: true, scope: "global", projects: [], timeout_seconds: 30, tool_count: 3, agent_support: { ...everywhere, antigravity: false }, tools: [],
  },
  {
    id: "linear-mcp", name: "Linear Workspace", transport: "http", enabled: true, state: "sign_in_needed", line: "Sign-in needed", url: "https://mcp.linear.app/sse",
    auth_kind: "oauth", has_secret: false, sign_in_on: ["mac"], scope: "global", projects: [], timeout_seconds: 30, tool_count: 0, agent_support: everywhere, tools: [],
  },
];

const skills = [
  {
    id: "delivery-audit", name: "delivery-audit", description: "Audits carrier cutoff rules, holiday tables, and regional timezone conversions across Shipping modules.",
    source: "project", path: `${project}/.hypergravity/skills/delivery-audit/SKILL.md`, enabled: true, is_hidden: false, scope: "project", projects: [project], script_count: 2, cues: ["runs_scripts"],
    body: "# Delivery Audit Skill\n\n1. Inspect `Shipping/Delivery.swift` for host-timezone leaks (`Calendar.current` without explicit `timeZone`).\n2. Run `swift test DeliveryTests` across UTC-7, UTC+0, and UTC+11 fixtures.\n3. Verify Friday evening dispatch rolls to the next business day in the destination city.",
  },
  {
    id: "customs-tariff", name: "customs-tariff", description: "Validates harmonized tariff codes and commercial invoice totals before manifest export.",
    source: "project", path: `${project}/.hypergravity/skills/customs-tariff/SKILL.md`, enabled: true, is_hidden: false, scope: "project", projects: [project], script_count: 1, cues: [],
  },
];

const web = { enabled: true, provider: "duckduckgo", custom_url: null, has_secret: false, allowed_domains: ["docs.swift.org", "developer.apple.com", "harbor.example.org"], blocked_domains: [] };
const folders = [{ path: `${project}/.hypergravity/skills`, name: "Harbor Skills", kind: "project", skill_count: 2 }];

const failed = (status, detail) => {
  throw JSON.stringify({ __hg_api_error__: true, status, detail });
};
const summary = ({ args: _args, env_keys: _keys, header_name: _header, tools: _tools, ...rest }) => rest;
const short = ({ body: _body, ...rest }) => rest;

// `?tools=` shows another state: empty, looking, old, away, error, many, signing, failed, key.
const more = {
  many: Array.from({ length: 9 }, (_, index) => ({
    ...servers[1], id: `rates-${index}`, name: `Carrier Rates API for region ${index + 1}`, line: "", ...(index === 2 ? { enabled: false, state: "off" } : index === 5 ? { schema_changed_count: 1 } : {}),
  })),
  failed: [{ ...servers[0], state: "failed", line: "", process: null, last_error: "The command “uvx” ended with code 1 before it answered." }],
};
const now = { servers, skills, web, folders };
let isRead = false;
function world(tools) {
  if (isRead) return now;
  isRead = true;
  if (tools === "empty" || tools === "looking") Object.assign(now, { servers: [], skills: [], folders: [], web: { ...web, enabled: false, allowed_domains: [] } });
  if (tools === "many") Object.assign(now, { servers: [...servers, ...more.many], folders: [...folders, { path: "C:\\Users\\robin\\Documents\\Harbor\\Shared material for all of the warehouses\\skills", name: "skills", kind: "added", skill_count: 3 }] });
  if (tools === "failed") now.servers = [...more.failed, ...servers.slice(1)];
  if (tools === "signing") now.servers = servers.map((one) => (one.id === "linear-mcp" ? { ...one, state: "signing_in", line: "Waiting for sign-in", sign_in: { state: "waiting", on: "mac", link: "https://linear.app/oauth/authorize?client_id=example", line: "Finish sign-in in your browser." } } : one));
  if (tools === "key") now.web = { ...web, provider: "custom", custom_url: "https://search.example.com/query", has_secret: true };
  return now;
}
const one = (list, id, what) => list.find((each) => each.id === id) ?? failed(404, `${what} not found.`);
const put = (list, next) => {
  const place = list.findIndex((each) => each.id === next.id);
  return place < 0 ? [...list, next] : list.with(place, next);
};
const change = (id, patch) => {
  const next = { ...one(now.servers, id, "MCP server"), ...patch };
  now.servers = put(now.servers, next);
  return next;
};

const questions = [
  [/^POST \/api\/tools\/servers$/, "Add tool server", ({ name }) => name, false],
  [/^DELETE .*\/sign-in$/, "Disconnect account", null, true, "You can connect again."],
  [/^DELETE \/api\/tools\/servers\//, "Remove MCP server", null, true],
  [/\/stop$/, "Stop MCP server", null, false],
  [/^PATCH \/api\/tools\/servers\//, "Change MCP server", null, false],
  [/^DELETE \/api\/tools\/skill-folders$/, "Remove folder", ({ path }) => path, true, "You can add the folder again. Its files won’t be deleted."],
  [/secret$/, "Change keys", () => "", true],
  [/^PATCH/, "Change access", () => "", false],
];

export const operations = {
  list_tools(_, { query }) {
    const tools = query.get("tools");
    if (tools === "old") failed(404, "Not Found");
    if (tools === "away") throw "Local service request failed: connection refused";
    if (tools === "error") failed(500, "Couldn’t read the tools file. It was left as it is.");
    const { servers, skills, web, folders } = world(tools);
    return { is_looking: tools === "looking", web, servers: servers.map(summary), skills: skills.map(short), skill_folders: folders };
  },
  get_tool_server: ({ id }, { query }) => one(world(query.get("tools")).servers, id, "MCP server"),
  update_tool_server({ id, patch: { tool_policies, ...patch } }) {
    const { tools } = one(now.servers, id, "MCP server");
    return change(id, { ...patch, tools: tools.map((tool) => ({ ...tool, mode: tool_policies?.[tool.name]?.mode ?? tool.mode })) });
  },
  create_tool_server: ({ payload }) => {
    now.servers = put(now.servers, { ...payload, id: "new-server", enabled: true, state: "connecting", line: "Connecting", has_secret: false, tool_count: 0, tools: [] });
    return now.servers.at(-1);
  },
  delete_tool_server({ id }) {
    now.servers = now.servers.filter((each) => each.id !== id);
    return { deleted: true };
  },
  stop_tool_server: ({ id }) => change(id, { state: "stopped", line: "Stopped", process: null }),
  retry_tool_server: ({ id }) => change(id, { state: "connecting", line: "Connecting", last_error: null }),
  set_tool_server_secret: ({ id }) => ({ has_secret: change(id, { has_secret: true }).has_secret, secret_names: [] }),
  start_tool_server_sign_in: ({ id }) => change(id, { state: "signing_in", line: "Waiting for sign-in", sign_in: { state: "waiting", on: "mac", link: "https://linear.app/oauth/authorize?client_id=example", line: "Open the sign-in page to continue." } }).sign_in,
  cancel_tool_server_sign_in: ({ id }) => change(id, { state: "sign_in_needed", line: "Sign-in needed", sign_in: null }),
  update_web_tool: ({ patch }) => (now.web = { ...now.web, ...patch }),
  set_web_tool_secret: ({ payload }) => ({ has_secret: (now.web = { ...now.web, has_secret: !payload.clear }).has_secret }),
  get_skill: ({ id }, { query }) => one(world(query.get("tools")).skills, id, "Skill"),
  update_skill({ id, patch }) {
    now.skills = put(now.skills, { ...one(now.skills, id, "Skill"), ...patch });
    return short(one(now.skills, id, "Skill"));
  },
  add_skill_folder({ path }) {
    now.folders = [...now.folders, { path, name: path.split(/[\\/]/).at(-1), kind: "added", skill_count: 0 }];
    return { looking: true };
  },
  remove_skill_folder({ path }) {
    now.folders = now.folders.filter((each) => each.path !== path);
    return { looking: true };
  },
};

/** The question for a change of the tools, as `sure.py` words it. */
export function toolsQuestion({ method, path, body }) {
  const [, action, nameOf, destructive, undo] = questions.find(([route]) => route.test(`${method} ${path}`)) ?? [];
  if (!action) return { required: false };
  const target = nameOf ? nameOf(body ?? {}) : one(now.servers, path.split("/")[4], "MCP server").name;
  return { required: true, action, title: target ? `${action} “${target}”?` : `${action}?`, facts: [], undo: undo ?? "This can’t be undone.", reversible: Boolean(undo), destructive, warning: null, code: "example" };
}
