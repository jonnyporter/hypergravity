import { useState } from "react";
import { count, nameOf } from "../../model/words";
import { ChoiceRow, Field, Labeled, Pill, Quiet, Rule, Segments, Sheet, SwitchRow } from "../mac";
import { Marked } from "../SessionRow";
import type { MergeState, MergeWork } from "./mergeWork";
import { HOSTS, type Host, type MergePicture } from "./model";
import { openUrl } from "./outside";
import { Note, Problem, Section } from "./parts";
import { signInNote } from "./Requests";

const hoursWords = (hours: number | null) =>
  hours === null ? "Never" : hours % 24 === 0 ? count(hours / 24, "day") : count(hours, "hour");

/** The three usual ones, and what was set elsewhere. */
function trashChoices(now: number | null): Array<number | null> {
  const hours = [...new Set([24, 168, ...(now === null ? [] : [now])])].sort((a, b) => a - b);
  return [null, ...hours];
}

function Account({ host, disabled, onChoose }: { host: Host; disabled: boolean; onChoose: (account: string) => void }) {
  const note = signInNote(host);
  const fallback = host.account ?? (host.kind ? HOSTS[host.kind]?.name : null);
  return (
    <div className="project-rule" role="radiogroup" aria-label="Account for this project">
      <p>Account for this project</p>
      {note ? (
        <Note>
          <Marked text={note} />
        </Note>
      ) : host.accounts.length === 0 ? (
        fallback && <Note>{fallback}</Note>
      ) : (
        host.accounts.map((one, index) => (
          <ChoiceRow key={one} title={one} isOn={host.account === one} rule={index > 0} disabled={disabled} onChoose={() => host.account !== one && onChoose(one)} />
        ))
      )}
    </div>
  );
}

function PublishSheet({ path, host, state, work, onClose }: { path: string; host: Host; state: MergeState; work: MergeWork; onClose: () => void }) {
  const [name, setName] = useState(nameOf(path));
  const [visibility, setVisibility] = useState<"private" | "public">("private");
  const [account, setAccount] = useState(host.account ?? host.accounts[0] ?? null);
  const isBusy = state.isPublishing;
  const publish = async () => {
    if (name.trim() && !isBusy && (await work.publish(name, visibility, account))) onClose();
  };
  return (
    <Sheet open onClose={() => !isBusy && onClose()} width={420} padding={26} label="Publish repository">
      <form
        className="project-sheet"
        onSubmit={(event) => {
          event.preventDefault();
          void publish();
        }}
      >
        <h2 className="mac-title">Publish repository</h2>
        <Labeled title="Repository name">{(id) => <Field id={id} value={name} autoFocus onChange={(event) => setName(event.target.value)} />}</Labeled>
        <Segments
          label="Publish repository"
          height={30}
          options={[
            { value: "private", title: "Private" },
            { value: "public", title: "Public" },
          ]}
          value={visibility}
          onChange={setVisibility}
        />
        {host.accounts.length > 0 && (
          <div className="project-rule is-plain" role="radiogroup" aria-label="Account for this project">
            <Note>Account for this project</Note>
            {host.accounts.map((one, index) => (
              <ChoiceRow key={one} title={one} isOn={account === one} rule={index > 0} onChoose={() => setAccount(one)} />
            ))}
          </div>
        )}
        {state.problem && <Problem text={state.problem} />}
        <div className="project-answers">
          <Pill disabled={isBusy} onClick={onClose}>
            Cancel
          </Pill>
          <Pill filled type="submit" disabled={isBusy || !name.trim()}>
            {isBusy ? "Publishing" : "Publish"}
          </Pill>
        </div>
      </form>
    </Sheet>
  );
}

/** What happens around merging in this project. */
export function Rules({ picture, state, work, isReadOnly }: { picture: MergePicture; state: MergeState; work: MergeWork; isReadOnly: boolean }) {
  const [isPublishing, setIsPublishing] = useState(false);
  const { autoTrashHours, stripAgentNames, fetchBeforeMerge, host, target } = picture;
  if (autoTrashHours === undefined && stripAgentNames === null && fetchBeforeMerge === null && !host) return null;
  const isLocked = isReadOnly || state.isSavingRules;
  const { published } = state;
  return (
    <Section space={0} label="Settings">
      {autoTrashHours !== undefined && (
        <div className="project-rule" role="radiogroup" aria-label="Move verified copies to Recycle Bin">
          <p>Move verified copies to Recycle Bin</p>
          {trashChoices(autoTrashHours).map((hours, index) => (
            <ChoiceRow
              key={hours ?? 0}
              title={hoursWords(hours)}
              isOn={autoTrashHours === hours}
              rule={index > 0}
              disabled={isLocked}
              onChoose={() => autoTrashHours !== hours && void work.updateRules({ auto_trash_hours: hours })}
            />
          ))}
        </div>
      )}
      {stripAgentNames !== null && (
        <SwitchRow
          title="Leave agent names out of commits"
          rule={autoTrashHours !== undefined}
          isOn={stripAgentNames}
          disabled={isLocked}
          onChange={(isOn) => void work.updateRules({ strip_agent_names: isOn })}
        />
      )}
      {fetchBeforeMerge !== null && (
        <SwitchRow title={`Fetch ${target} before starting or merging`} isOn={fetchBeforeMerge} disabled={isLocked} onChange={(isOn) => void work.updateRules({ fetch_before_merge: isOn })} />
      )}
      {host && <Account host={host} disabled={isLocked} onChoose={(account) => void work.updateRules({ host_account: account })} />}
      {published && (
        <div className="project-rule-end has-line">
          <Note>Repository published</Note>
          {published.url && (
            <Quiet tone="accent" icon="outside" onClick={() => openUrl(published.url!)}>
              Open on {HOSTS[published.host ?? "github"]?.name ?? "GitHub"}
            </Quiet>
          )}
        </div>
      )}
      <div className="project-rule-end has-line">
        <Quiet disabled={isLocked} onClick={() => void work.updateRules({ revoke_hooks: "all" })}>
          Revoke trusted hooks
        </Quiet>
        {host?.signedIn && (
          <Quiet
            tone="accent"
            disabled={isReadOnly || state.isPublishing}
            onClick={() => {
              work.dismissProblem();
              setIsPublishing(true);
            }}
          >
            Publish repository
          </Quiet>
        )}
      </div>
      <Rule />
      {isPublishing && host && <PublishSheet path={picture.path || work.path} host={host} state={state} work={work} onClose={() => setIsPublishing(false)} />}
    </Section>
  );
}
