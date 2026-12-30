import { useId, useState } from "react";
import { Pill, Quiet, Segments, Sheet } from "../../mac";
import { customAddress, leavesOrigin, webChanges, webForm, webProblem } from "./forms";
import type { Web } from "./model";
import { FieldLabel, LinesField, NoteBox, TextField, useFirstField } from "./parts";
import { saveWeb, saveWebKey, useTools, type Outcome } from "./store";

const PROVIDERS = [{ value: "duckduckgo", title: "DuckDuckGo" }, { value: "custom", title: "Custom" }] as const;

export function WebSheet({ web, onClose }: { web: Web; onClose: () => void }) {
  const [form, setForm] = useState(() => webForm(web));
  const [key, setKey] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [isSaving, setIsSaving] = useState(false);
  const isBusy = useTools((state) => state.isSavingWeb) || isSaving;
  const hasSecret = useTools((state) => state.snapshot?.web.hasSecret) ?? web.hasSecret;
  const title = useId();
  const fields = useFirstField();
  const put = (patch: Partial<typeof form>) => setForm({ ...form, ...patch });

  const run = async (steps: () => Promise<Outcome>): Promise<boolean> => {
    setIsSaving(true);
    const { isDone, problem } = await steps();
    setIsSaving(false);
    setError(problem);
    return isDone;
  };
  const save = async () => {
    if (isBusy) return;
    const problem = webProblem(form);
    if (problem) return setError(problem);
    const isSaved = await run(async () => {
      const saved = await saveWeb(webChanges(form, web));
      const pending = key.trim();
      if (!saved.isDone || !pending) return saved;
      setKey("");
      return saveWebKey(pending);
    });
    if (isSaved) onClose();
  };

  return (
    <Sheet open onClose={onClose} width={480} padding={26} label="Web search and reading">
      <form
        className="pt-sheet"
        aria-labelledby={title}
        onSubmit={(event) => {
          event.preventDefault();
          void save();
        }}
      >
        <h2 id={title} className="mac-title">Web search and reading</h2>
        <div ref={fields} className="pt-fields">
          <div className="pt-choice">
            <FieldLabel>Provider</FieldLabel>
            <Segments label="Provider" height={30} options={PROVIDERS} value={form.provider} onChange={(provider) => put({ provider })} />
          </div>
          {form.provider === "custom" && (
            <TextField label="Search address" placeholder="https://search.example.com/query" value={form.customUrl} onChange={(customUrl) => put({ customUrl })} />
          )}
          {hasSecret && leavesOrigin(web.customUrl, customAddress(form)) && <NoteBox>Changing this address deletes the saved key.</NoteBox>}
          {(form.provider === "custom" || hasSecret) && (
            <TextField
              label="API key"
              type="password"
              autoComplete="new-password"
              placeholder="Paste key"
              value={key}
              onChange={setKey}
              trailing={
                <span className="pt-key-state">
                  {hasSecret ? "Saved" : "Not set"}
                  {hasSecret && <Quiet row tone="bad" disabled={isBusy} onClick={() => void run(() => saveWebKey(null))}>Clear key</Quiet>}
                </span>
              }
            />
          )}
          <LinesField label="Allowed domains" placeholder="docs.rs, github.com" value={form.allowed} onChange={(allowed) => put({ allowed })} />
          <LinesField label="Blocked domains" placeholder="One domain per line" value={form.blocked} onChange={(blocked) => put({ blocked })} />
          {error && <p className="pt-error" role="alert">{error}</p>}
        </div>
        <div className="pt-answers">
          <Pill onClick={onClose}>Cancel</Pill>
          <Pill filled type="submit" disabled={isBusy}>Save</Pill>
        </div>
      </form>
    </Sheet>
  );
}
