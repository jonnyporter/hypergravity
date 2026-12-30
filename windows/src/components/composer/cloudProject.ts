import { count } from "../../model/words";
import type { CloudReceipt } from "../side/cloud";

/** What the helper knows about a project that Claude’s cloud could work on. */
export interface CloudProject {
  repository?: string | null;
  branch?: string | null;
  available?: boolean | null;
  /** Something was started there before, so nobody is asked again. */
  agreed?: boolean | null;
  sessions?: CloudReceipt[] | null;
  /** The branch is on GitHub. Unknown until somebody asks for the cloud. */
  pushed?: boolean | null;
  /** What is only on this computer. */
  commits?: number | null;
  files?: number | null;
  /** The history holds something that looks like a key. */
  warning?: boolean | null;
}

export interface CloudStartState {
  project: CloudProject | null;
  isChosen: boolean;
  isBusy: boolean;
  isChecking: boolean;
  isOffline: boolean;
  isAsking: boolean;
  problem: string | null;
  /** The session that was just started, until its page is closed. */
  opened: CloudReceipt | null;
}

export const CloudWords = {
  here: "This computer",
  cloud: "Claude’s cloud",
  start: "Start in cloud",
  title: "Use Claude’s cloud for this project?",
  stay: "Local edits and unpushed commits stay on this computer.",
  privacy: "Anthropic receives your messages and repository and branch names. Claude can read pushed code and uses your plan and cloud permissions.",
  history: "Its history holds a file that may contain keys.",
  undo: "This can’t be undone.",
  missing: "Push this branch to GitHub first.",
  check: "Couldn’t check this branch. Check GitHub access on this computer.",
  checking: "Checking GitHub…",
  starting: "Starting in Claude’s cloud…",
  textOnly: "Claude’s cloud takes text only. Remove attachments or choose This computer.",
  unavailable: "Check the project and your Claude sign-in.",
  offline: "Can’t refresh cloud sessions. Trying again.",
  uncertain: "Claude may have started. Check its page before sending again.",
  countFailed: "Couldn’t count local changes.",
};

export const offersCloud = (project: CloudProject | null): boolean => Boolean(project?.available && project.repository && project.branch);

/** What the cloud would not see. */
export function remainingOf({ commits, files }: CloudProject): string {
  if (commits == null || files == null) return CloudWords.countFailed;
  const parts = [commits > 0 && count(commits, "commit"), files > 0 && count(files, "file")].filter(Boolean);
  return parts.length ? `${parts.join(" and ")} ${commits + files === 1 ? "stays" : "stay"} on this computer` : "";
}

/** The line below the box, or nothing when all is well. */
export function cloudNotice({ project, isChosen, isChecking, isOffline, problem }: CloudStartState): string {
  if (!isChosen || !project) return "";
  if (problem) return problem;
  if (isChecking) return CloudWords.checking;
  if (isOffline) return CloudWords.offline;
  if (!offersCloud(project)) return CloudWords.unavailable;
  if (project.pushed == null) return CloudWords.check;
  return [!project.pushed && CloudWords.missing, remainingOf(project)].filter(Boolean).join(" ");
}

export const canPush = ({ project, isChecking, isBusy, isOffline }: CloudStartState): boolean =>
  !isChecking && !isBusy && !isOffline && (project?.pushed === false || (project?.commits ?? 0) > 0);

export const canSendToCloud = ({ project, isChosen, isBusy, isChecking, isAsking, isOffline }: CloudStartState, text: string): boolean =>
  isChosen && !isBusy && !isChecking && !isAsking && !isOffline && offersCloud(project) && project?.pushed === true && text.trim() !== "";
