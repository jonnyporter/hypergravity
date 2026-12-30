// The floating panels: Slingshot, Quick question and the tray.
const soon = (hours) => new Date(Date.now() + hours * 3_600_000).toISOString();

const about = {
  ready: { is_there: true, is_on: true, asks: "each", text: "", permissions: [] },
  permission: {
    is_there: true, is_on: true, asks: "each", text: "",
    permissions: [{ name: "accessibility", title: "Use apps", text: "Lets Slingshot click and type.", is_given: false, is_needed: true }],
  },
};

const numbers = { name: "Excel", id: "C:\\Program Files\\Microsoft Office\\root\\Office16\\EXCEL.EXE" };
const send = {
  kind: "step", title: "Send “Travel expenses”?", text: "To Dana Whitfield", app: { name: "Outlook", id: "outlook" }, window: "Travel expenses",
  choices: [{ decision: "approve", words: "Send" }, { decision: "reject", words: "Don’t send" }],
};
const useApp = {
  kind: "app", title: "Let Slingshot use Excel?", text: "It can see its windows, click and type.", app: numbers,
  choices: [{ decision: "approve", words: "Allow" }, { decision: "approve_session", words: "Allow in this session" }, { decision: "reject", words: "Don’t allow" }],
};

const said = (id, role, content) => ({ id, session_id: "0", role, content, created_at: soon(-0.1) });
const approval = (question) => ({ id: "a1", session_id: "0", tool_name: "computer_use_app", arguments_json: JSON.stringify(question), command: null, diff_preview: null, sandboxed: false, created_at: soon(0) });

/** `?window=slingshot&sling=working`: what the panel holds in each of its states. */
const talk = [said("1", "user", "Add these receipts to my travel expenses."), said("2", "assistant", "I found three receipts.")];
export const slingshot = {
  ready: {},
  listening: { hears: { isOn: true, isListening: true, partial: "Add these receipts to my travel", error: null } },
  thinking: { sessionId: "0", messages: talk.slice(0, 1), isWorking: true, thinking: "Looking for the receipts in Downloads" },
  working: { sessionId: "0", messages: talk, isWorking: true, action: "Adding the second receipt in Excel" },
  answer: { sessionId: "0", messages: [...talk, said("3", "assistant", "All three receipts are in **Travel expenses**. The total is $184.20.")] },
  approval: { sessionId: "0", messages: talk, isWorking: true, approval: approval(useApp), approvals: [approval(useApp)] },
  send: { sessionId: "0", messages: talk, isWorking: true, approval: approval(send), approvals: [approval(send)] },
  error: { sessionId: "0", messages: talk.slice(0, 1), failure: "Excel closed before the receipts were added.", drafts: ["Use the euro column instead."] },
};

export const given = {
  "GET /api/devices": { devices: [{ id: "phone", name: "Sam’s iPhone", connected: true, route: "direct", created_at: soon(-400) }] },
  "GET /api/computer/apps": { apps: [] },
};
export const operations = {
  ready_model: {},
  get_computer: (_, { query }) => (query.get("window") === "slingshot" ? about[query.get("sling")] ?? about.ready : { ...about.ready, is_there: query.get("hands") === "1" }),
};

const query = new URLSearchParams(location.search);
if (query.get("window") === "slingshot") {
  const wanted = slingshot[query.get("sling")];
  const timer = setInterval(async () => {
    if (!document.querySelector(".hg-sling")) return;
    const { questionOf } = await import("/src/model/computer.ts");
    const { slingshot: sling } = await import("/src/state/slingshot.ts");
    if (!wanted || !sling.isReady) return;
    clearInterval(timer);
    sling.set({ hears: { isOn: true, isListening: true, partial: "", error: null }, ...wanted, question: wanted.approval ? questionOf(wanted.approval) : null });
  }, 100);
}
