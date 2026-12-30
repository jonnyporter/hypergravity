import { useState } from "react";
import { api } from "../../api/client";
import type { AgentInfo } from "../../types/hypergravity";
import { confirmed } from "../SureModal";
import { ChoiceRow, Labeled, Segments, SwitchRow } from "../mac";
import { readArguments, readEndpoint, type EndpointDraft } from "./agentForms";
import { FormSheet, Line } from "./forms";
import type { Agent } from "./wire";

interface AddProps {
  onAdded: (agent: AgentInfo) => void;
  onClose: () => void;
}

export function AccountSheet({ kind: first, makers, onAdded, onClose }: AddProps & { kind: string; makers: Agent[] }) {
  const [kind, setKind] = useState(first);
  const [label, setLabel] = useState("");
  return (
    <FormSheet
      title="Add another account"
      note="Each account keeps its own sign-in folder. Hypergravity never reads your password or login."
      width={440}
      save="Add"
      saving="Adding account"
      onClose={onClose}
      onSave={async () => {
        if (!label.trim()) return "Enter an account name.";
        onAdded(await api.addAgentAccount(kind, label.trim()));
      }}
    >
      {makers.length > 1 && (
        <div className="mac-labeled">
          <span className="set-form-label">Agent</span>
          <div className="set-makers" role="radiogroup" aria-label="Agent">
            {makers.map((maker, index) => (
              <ChoiceRow key={maker.id} title={maker.name} isOn={kind === maker.id} rule={index > 0} onChoose={() => setKind(maker.id)} />
            ))}
          </div>
        </div>
      )}
      <Line title="Account name" placeholder="Work" value={label} onChange={setLabel} isFirst />
    </FormSheet>
  );
}

export function ProgramSheet({ onAdded, onClose }: AddProps) {
  const [name, setName] = useState("");
  const [command, setCommand] = useState("");
  const [args, setArgs] = useState("");
  return (
    <FormSheet
      title="Add agent program"
      note="Hypergravity runs the program once to verify ACP version 1 before saving it."
      width={460}
      save="Add"
      saving="Checking program"
      onClose={onClose}
      onSave={async () => {
        if (!name.trim()) return "Enter a name.";
        if (!command.trim()) return "Enter a command path.";
        onAdded(await api.addAcpAgent(name.trim(), command.trim(), readArguments(args)));
      }}
    >
      <Line title="Name" placeholder="Name" value={name} onChange={setName} isFirst />
      <Line title="Command path" placeholder={"C:\\Tools\\agent.exe"} mono value={command} onChange={setCommand} />
      <Line title="Arguments" placeholder="acp" mono value={args} onChange={setArgs} />
    </FormSheet>
  );
}

export function EndpointSheet({ endpoint, onAdded, onClose }: AddProps & { endpoint?: Agent }) {
  const known = endpoint?.default_model && endpoint.default_model !== "default" ? endpoint.default_model : "";
  const [draft, setDraft] = useState<EndpointDraft>({
    name: endpoint?.name ?? "",
    protocol: endpoint?.protocol ?? "openai",
    address: endpoint?.base_url ?? "",
    model: known,
    moreModels: (endpoint?.models ?? []).map(({ id }) => id).filter((id) => id !== endpoint?.default_model).join("\n"),
    key: "",
    removesKey: false,
  });
  const change = (patch: Partial<EndpointDraft>) => setDraft((now) => ({ ...now, ...patch }));
  return (
    <FormSheet
      title={endpoint ? "Edit endpoint" : "Add model address"}
      note="API keys stay in Windows Credential Manager. Hypergravity never shows, logs, or passes them to other agents."
      width={480}
      save={endpoint ? "Save" : "Add"}
      saving="Saving"
      onClose={onClose}
      onSave={async () => {
        const fields = readEndpoint(draft, !endpoint);
        if (typeof fields === "string") return fields;
        if (!endpoint) return onAdded(await api.createEndpoint({ ...fields, api_key: fields.api_key ?? "" }));
        const check = { method: "PATCH", path: `/api/agents/endpoints/${encodeURIComponent(endpoint.id)}`, body: { ...fields } } as const;
        const changed = await confirmed({ title: `Change keys for ${endpoint.name}?`, confirmLabel: "Change keys", destructive: true, check }, (code) => api.updateEndpoint(endpoint.id, fields, code));
        if (!changed) return "";
        onAdded(changed);
      }}
    >
      <Line title="Name" placeholder="OpenRouter" value={draft.name} onChange={(name) => change({ name })} isFirst />
      <div className="mac-labeled">
        <span className="set-form-label">Protocol</span>
        <Segments
          label="Protocol"
          height={30}
          options={[
            { value: "openai", title: "OpenAI" },
            { value: "anthropic", title: "Anthropic" },
          ]}
          value={draft.protocol}
          onChange={(protocol) => change({ protocol })}
        />
      </div>
      <Line title="Address" placeholder="https://openrouter.ai/api/v1" mono value={draft.address} onChange={(address) => change({ address })} />
      <Line title="Default model" placeholder="anthropic/claude-sonnet-4" mono value={draft.model} onChange={(model) => change({ model })} />
      <Labeled title="More models">
        {(id) => <textarea id={id} className="set-field is-mono" spellCheck={false} value={draft.moreModels} onChange={(event) => change({ moreModels: event.target.value })} />}
      </Labeled>
      <Line title="API key" placeholder={endpoint ? "Leave empty to keep saved key" : "Enter API key"} mono secret disabled={draft.removesKey} value={draft.key} onChange={(key) => change({ key })} />
      {endpoint && <SwitchRow title="Remove saved key" rule={false} isOn={draft.removesKey} onChange={(removesKey) => change({ removesKey, ...(removesKey ? { key: "" } : {}) })} />}
    </FormSheet>
  );
}
