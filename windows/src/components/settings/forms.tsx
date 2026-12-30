import { useState, type FormEvent, type ReactNode } from "react";
import { Labeled, Pill, ProblemLine, Sheet } from "../mac";
import { saidBy } from "./agentForms";
import { startsHere } from "./parts";

interface FormProps {
  title: string;
  note: string;
  width: number;
  save: string;
  saving: string;
  /** Throws, or gives back the sentence that says what is missing. Empty if the person changed their mind. */
  onSave: () => Promise<string | void>;
  onClose: () => void;
  children: ReactNode;
}

/** A sheet with fields. It closes when everything is saved. */
export function FormSheet({ title, note, width, save, saving, onSave, onClose, children }: FormProps) {
  const [problem, setProblem] = useState<string | null>(null);
  const [isSaving, setIsSaving] = useState(false);
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (isSaving) return;
    setProblem(null);
    setIsSaving(true);
    try {
      const missing = await onSave();
      if (missing === undefined) onClose();
      else setProblem(missing || null);
    } catch (error) {
      setProblem(saidBy(error));
    }
    setIsSaving(false);
  };
  return (
    <Sheet open onClose={onClose} label={title} width={width} padding={26}>
      <form className="set-form" onSubmit={submit}>
        <h2 className="mac-title">{title}</h2>
        <p className="set-note">{note}</p>
        <fieldset disabled={isSaving}>{children}</fieldset>
        {problem && <ProblemLine text={problem} onClose={() => setProblem(null)} />}
        <div className="set-form-end">
          <Pill onClick={onClose}>Cancel</Pill>
          <Pill filled type="submit" disabled={isSaving}>{isSaving ? saving : save}</Pill>
        </div>
      </form>
    </Sheet>
  );
}

interface LineProps {
  title: string;
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
  mono?: boolean;
  secret?: boolean;
  isFirst?: boolean;
  disabled?: boolean;
}

export function Line({ title, value, onChange, placeholder, mono, secret, isFirst, disabled }: LineProps) {
  return (
    <Labeled title={title}>
      {(id) => (
        <input
          id={id}
          ref={isFirst ? startsHere : undefined}
          className={`set-field ${mono ? "is-mono" : ""}`}
          type={secret ? "password" : "text"}
          autoComplete={secret ? "new-password" : "off"}
          spellCheck={false}
          disabled={disabled}
          placeholder={placeholder}
          value={value}
          onChange={(event) => onChange(event.target.value)}
        />
      )}
    </Labeled>
  );
}
