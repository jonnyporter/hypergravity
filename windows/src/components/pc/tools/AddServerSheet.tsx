import { useId, useState } from "react";
import { Pill, Segments, Sheet } from "../../mac";
import { NEW_SERVER, PROJECT_EXAMPLE, newServer, serverProblem } from "./forms";
import { FieldLabel, LinesField, NoteBox, SCOPES, TextField, chooseFolder, useFirstField } from "./parts";
import { createServer, useTools } from "./store";

export const COMMAND_WARNING = "This command runs on your computer with your account. It does not receive your Hypergravity pairing key.";
const TRANSPORTS = [{ value: "http", title: "Remote address" }, { value: "stdio", title: "Local command" }] as const;
const SIGN_INS = [{ value: "none", title: "None" }, { value: "oauth", title: "OAuth" }, { value: "header", title: "Header key" }] as const;

export function AddServerSheet({ onClose, onAdded }: { onClose: () => void; onAdded: (id: string) => void }) {
  const [form, setForm] = useState(NEW_SERVER);
  const [error, setError] = useState<string | null>(null);
  const isCreating = useTools((state) => state.isCreating);
  const title = useId();
  const fields = useFirstField();
  const put = (patch: Partial<typeof form>) => setForm((now) => ({ ...now, ...patch }));

  const add = async () => {
    if (isCreating) return;
    const problem = serverProblem(form);
    if (problem) return setError(problem);
    const answer = await createServer(newServer(form));
    setError(answer.problem);
    if (answer.id) onAdded(answer.id);
  };

  return (
    <Sheet open onClose={onClose} width={500} padding={26} label="Add server">
      <form
        className="pt-sheet"
        aria-labelledby={title}
        onSubmit={(event) => {
          event.preventDefault();
          void add();
        }}
      >
        <h2 id={title} className="mac-title">Add server</h2>
        <div ref={fields} className="pt-fields is-scrolling">
          <TextField label="Name" className="is-plain" placeholder="Linear" value={form.name} onChange={(name) => put({ name })} />
          <div className="pt-choice">
            <FieldLabel>Connection</FieldLabel>
            <Segments label="Connection" height={30} options={TRANSPORTS} value={form.transport} onChange={(transport) => put({ transport })} />
          </div>
          {form.transport === "http" ? (
            <>
              <TextField label="Address" placeholder="https://mcp.example.com/mcp" value={form.url} onChange={(url) => put({ url })} />
              <div className="pt-choice">
                <FieldLabel>Sign-in</FieldLabel>
                <Segments label="Sign-in" height={30} options={SIGN_INS} value={form.authKind === "env" ? "none" : form.authKind} onChange={(authKind) => put({ authKind })} />
              </div>
              {form.authKind === "header" && (
                <TextField label="Header name" placeholder="Authorization" value={form.headerName} onChange={(headerName) => put({ headerName })} />
              )}
            </>
          ) : (
            <>
              <NoteBox>{COMMAND_WARNING}</NoteBox>
              <TextField label="Command" placeholder="npx" value={form.command} onChange={(command) => put({ command })} />
              <TextField label="Arguments" placeholder="-y server-package" value={form.args} onChange={(args) => put({ args })} />
              <LinesField label="Environment variables" placeholder="One name per line" value={form.envKeys} onChange={(envKeys) => put({ envKeys })} />
            </>
          )}
          <div className="pt-choice">
            <FieldLabel>Scope</FieldLabel>
            <Segments label="Scope" height={30} options={SCOPES} value={form.scope} onChange={(scope) => put({ scope })} />
          </div>
          {form.scope === "project" && (
            <div className="pt-beside">
              <TextField label="Project folder" placeholder={PROJECT_EXAMPLE} value={form.project} onChange={(project) => put({ project })} />
              <Pill className="pt-below-label pt-tall" onClick={() => void chooseFolder((project) => put({ project }))}>Choose</Pill>
            </div>
          )}
          <TextField label="Timeout (seconds)" inputMode="numeric" placeholder="30" value={form.timeout} onChange={(timeout) => put({ timeout })} />
          {error && <p ref={(line) => line?.scrollIntoView({ block: "nearest" })} className="pt-error" role="alert">{error}</p>}
        </div>
        <div className="pt-answers">
          <Pill onClick={onClose}>Cancel</Pill>
          <Pill filled type="submit" disabled={isCreating}>Add</Pill>
        </div>
      </form>
    </Sheet>
  );
}
