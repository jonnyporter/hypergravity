import { useEffect, useState, type ReactNode } from "react";
import { api, ApiError } from "../../api/client";
import type { SureFacts } from "../../types/hypergravity";
import { Pill, Sheet } from "../mac";
import { useApprovalGuard } from "../SureModal";
import { Problem } from "./parts";
import { Sure as Words } from "./words";
import "../../styles/sure.css";

/** One change with its fields and with what the helper says about it. Other words in a field ask the helper again. */
export function SureForm({ title, action, path, request, isAllowed, submit, onClose, children }: {
  title: string;
  action: string;
  path: string;
  request: Record<string, unknown>;
  isAllowed: boolean;
  /** Answers whether all of it is done, and then the form closes. */
  submit: (code?: string) => Promise<boolean>;
  onClose: () => void;
  children: ReactNode;
}) {
  const key = JSON.stringify([path, request]);
  const [known, setKnown] = useState<{ key: string; facts: SureFacts } | null>(null);
  const [failed, setFailed] = useState(false);
  const [tries, setTries] = useState(0);
  const [isBusy, setBusy] = useState(false);
  const facts = known?.key === key ? known.facts : null;
  const isArmed = useApprovalGuard(facts ? `${key} ${facts.code ?? ""}` : null);

  useEffect(() => {
    let isOver = false;
    setFailed(false);
    const timer = window.setTimeout(() => {
      api.checkSure("POST", path, request).then(
        (answer) => !isOver && setKnown({ key, facts: answer }),
        () => !isOver && setFailed(true)
      );
    }, 180);
    return () => {
      isOver = true;
      window.clearTimeout(timer);
    };
  }, [key, tries]);

  const send = async () => {
    setBusy(true);
    try {
      if (await submit(facts!.code ?? "")) return onClose();
      setKnown(null);
      setTries((now) => now + 1);
    } catch (error) {
      // It stands differently now. The new facts take the place of the old ones.
      if (error instanceof ApiError && error.sure) setKnown({ key, facts: error.sure });
    } finally {
      setBusy(false);
    }
  };
  const lines = ((facts?.facts ?? facts?.lines ?? []) as string[]).filter((line) => line !== facts?.afterwards);
  const { afterwards, undo } = (facts ?? {}) as { afterwards?: string | null; undo?: string | null };
  const row = (label: string, value: ReactNode) => (
    <>
      <dt>{label}</dt>
      <dd>{value}</dd>
    </>
  );
  return (
    <Sheet open onClose={() => !isBusy && onClose()} width={456} padding={26} label={title}>
      <div className="sure">
        <div className="sure-details">
          <div className="sure-head">
            <h2 className="mac-title">{title}</h2>
            {facts?.warning && <p className="is-bad">{facts.warning}</p>}
          </div>
          {facts && (
            <dl className="sure-facts">
              {lines.length > 0 && row(Words.detail, lines.map((line, index) => <span key={index}>{line}</span>))}
              {afterwards && row(Words.afterwards, afterwards)}
              {row(Words.undoLabel, undo ?? Words.undo)}
            </dl>
          )}
          <fieldset className="side-form-fields" disabled={isBusy}>{children}</fieldset>
          {failed ? (
            <Problem text={Words.unavailable} />
          ) : (
            !facts && (
              <p className="sure-wait" role="status">
                <span className="sure-spinner" aria-hidden="true" />
                {Words.look}
              </p>
            )
          )}
        </div>
        <div className="sure-answers">
          <Pill disabled={isBusy} onClick={onClose}>{Words.cancel}</Pill>
          {failed ? (
            <Pill onClick={() => setTries(tries + 1)}>{Words.retry}</Pill>
          ) : (
            <Pill filled removes={facts?.destructive === true} disabled={!isArmed || !isAllowed || isBusy} onClick={() => void send()}>{action}</Pill>
          )}
        </div>
      </div>
    </Sheet>
  );
}
