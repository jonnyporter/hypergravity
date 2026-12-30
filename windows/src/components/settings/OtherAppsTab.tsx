import { useEffect, useState } from "react";
import { api } from "../../api/client";
import { useApp, wordsOf } from "../../state/app";
import type { ComputerAbout } from "../../types/hypergravity";
import { ChoiceRow, MacLabel, Pill, Quiet, SwitchRow } from "../mac";
import { confirmed } from "../SureModal";
import { isRouteMissing, useEvery } from "./helper";
import { Heading, Note, Said } from "./parts";

const ASKS = [
  { value: "each", title: "Each app and serious steps", note: "They ask once for each app, and before they send, buy, publish or delete." },
  { value: "serious", title: "Only serious steps", note: "They use any app, and ask before they send, buy, publish or delete." },
  { value: "never", title: "Never", note: "They do everything without asking. Rules still ask." },
] as const;

const UNTIL: Record<string, string> = { run: "Until this task is done", session: "In this session", project: "In this project" };

interface Grant {
  owner: string;
  project: string;
  title: string;
  allowed: { what: string; kind: string; name: string; line: string; until: string };
}

interface Learned {
  id: string;
  /** Seconds since 1970. */
  saved?: number | null;
  app: string;
  steps: string[];
}

/** What agents may do in other apps, and every yes that still counts. */
export function OtherAppsTab() {
  const isConnected = useApp((state) => state.isConnected);
  const [about, setAbout] = useState<ComputerAbout | null>(null);
  const [grants, setGrants] = useState<Grant[] | null>(null);
  const [learned, setLearned] = useState<Learned[]>([]);
  const [problem, setProblem] = useState<string | null>(null);
  const [isOlder, setIsOlder] = useState(false);

  const load = async () => {
    try {
      setAbout(await api.getComputer());
      setProblem(null);
      setIsOlder(false);
    } catch (error) {
      if (isRouteMissing(error)) setIsOlder(true);
      else setProblem(wordsOf(error));
    }
  };
  useEffect(() => {
    if (!isConnected) return;
    void load();
    window.addEventListener("focus", load);
    return () => window.removeEventListener("focus", load);
  }, [isConnected]);
  useEvery(isConnected && !isOlder ? 2000 : null, async () => {
    try {
      setGrants((await api.listComputerGrants()).grants as Grant[]);
      setLearned((await api.listComputerLearned()).learned as Learned[]);
    } catch {
      // It is asked again in a moment.
    }
  });

  const act = async (work: () => Promise<void>) => {
    try {
      await work();
      setProblem(null);
    } catch (error) {
      setProblem(wordsOf(error));
    }
  };
  const change = (patch: Parameters<typeof api.updateComputer>[0]) =>
    act(async () => {
      const question = { title: "Let agents work in your apps?", confirmLabel: patch.asks ? "Allow without asking" : "Allow app use", check: { method: "PATCH", path: "/api/computer", body: patch } } as const;
      const answer = await confirmed(question, (code) => api.updateComputer(patch, code));
      if (answer) setAbout(answer as unknown as ComputerAbout);
    });
  const takeBack = (what: { owner: string; until: string; what: string }) =>
    act(async () => {
      const question = { title: "Remove permission?", confirmLabel: "Remove permission", check: { method: "POST", path: "/api/computer/revoke", body: what } } as const;
      const answer = await confirmed(question, (code) => api.revokeComputerGrant(what, code));
      if (answer) setGrants(answer.grants as Grant[]);
    });

  if (!isConnected) return <Said>Not connected</Said>;
  if (isOlder) return <Said>Update Hypergravity on your computer to let agents work in other apps.</Said>;
  return (
    <>
      {!about && !problem && <Said>Loading</Said>}
      {!about && problem && (
        <Pill small onClick={() => (setProblem(null), void load())}>Try again</Pill>
      )}
      {about && !about.is_there && <Said>Agents can’t work in other apps on this computer yet.</Said>}
      {about?.is_there && (
        <>
          <SwitchRow
            rule={false}
            title="Work in other apps"
            note={about.is_on ? "Agents can work in your apps in every session." : "Agents can’t see or use your apps."}
            isOn={about.is_on === true}
            onChange={(is_on) => void change({ is_on })}
          />
          {about.is_on && about.asks && (
            <div role="radiogroup" aria-label="When agents ask" style={{ paddingTop: 20 }}>
              <MacLabel style={{ paddingBottom: 2 }}>When agents ask</MacLabel>
              {ASKS.map((one) => (
                <ChoiceRow key={one.value} title={one.title} note={one.note} rule={one.value !== "each"} isOn={one.value === about.asks} onChoose={() => void change({ asks: one.value })} />
              ))}
              <Note tone="dim" style={{ paddingTop: 6 }}>Password, banking and terminal apps always stay closed to agents.</Note>
            </div>
          )}
        </>
      )}
      {grants && (about?.is_there || grants.length > 0) && (
        <>
          <Heading>What agents can use</Heading>
          {!grants.length && <Note>Nothing is allowed yet</Note>}
          {grants.map(({ owner, project, title, allowed }) => {
            const where = [title, project].filter(Boolean);
            return (
              <div key={`${owner} ${allowed.until} ${allowed.what}`} className="set-grant">
                <div>
                  <p>{allowed.line}</p>
                  {allowed.kind === "files" && <Note>{allowed.what.split(" ").slice(2).join(" ")}</Note>}
                  <Note>{[UNTIL[allowed.until], ...where].filter(Boolean).join(" · ")}</Note>
                </div>
                <Quiet
                  aria-label={["Take back", allowed.line, ...where].join(", ")}
                  onClick={() => void takeBack({ owner, until: allowed.until, what: allowed.what })}
                >
                  Take back
                </Quiet>
              </div>
            );
          })}
        </>
      )}
      {learned.length > 0 && (
        <>
          <Heading>Learned Slingshot tasks</Heading>
          <Note>This computer can suggest steps for similar tasks. Each task needs fresh entries.</Note>
          {learned.map((task) => (
            <div key={task.id} className="set-grant is-plain">
              <div>
                <p>{[task.app, task.saved && new Date(task.saved * 1000).toLocaleString("en-US", { dateStyle: "medium", timeStyle: "short" })].filter(Boolean).join(" · ")}</p>
                <Note>{task.steps.join(" · ")}</Note>
              </div>
              <Quiet onClick={() => void act(async () => setLearned((await api.deleteComputerLearned(task.id)).learned as Learned[]))}>Remove</Quiet>
            </div>
          ))}
        </>
      )}
      {about && problem && <Note tone="bad" style={{ paddingTop: 8 }}>{problem}</Note>}
    </>
  );
}
