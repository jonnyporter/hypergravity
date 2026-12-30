import { readDraft, saidIn, type GivenFile } from "../components/composer/draft";
import { keysIn } from "../components/composer/keyFinder";
import { MOST_PICTURES } from "../components/composer/pictures";
import type { SessionDelivery, TurnWorker } from "../types/hypergravity";

/** Which conversation a message was written for, and how that one looked. */
export interface DeliveryAddress {
  server_id: string;
  stamp: string;
}

/** A message that was sent while the helper was away. It goes out by itself once the helper is back. */
export interface WaitingMessage {
  id: string;
  sessionId: string;
  title: string;
  address: DeliveryAddress;
  lastId: string | null;
  afterId: string | null;
  /** In seconds since 1970. */
  writtenAt: number;
  /** As it stood in the box, with its documents at the end. */
  text: string;
  images: string[];
  worker: TurnWorker | null;
  state: "waiting" | "checking" | "old" | "changed" | "gone" | "blocked";
}

const MOST_LETTERS = 1_000_000;

export const accepts = (text: string, images: string[]): boolean =>
  text.length <= MOST_LETTERS && images.length <= MOST_PICTURES && (text.trim() !== "" || images.length > 0) && keysIn(text).length === 0;

export const documentsOf = (row: WaitingMessage): GivenFile[] => readDraft(row.text).given;

/** Asks what became of it. Nothing of what it says is in here, so no helper can deliver half of it. */
export const lookOf = ({ id, address, lastId, afterId, writtenAt }: WaitingMessage): SessionDelivery => ({
  id,
  server_id: address.server_id,
  stamp: address.stamp,
  last_id: lastId,
  after_id: afterId,
  written_at: writtenAt,
});

/** The message itself, with what the helper calls its documents. */
export function requestOf(row: WaitingMessage, files: Array<{ id: string; title: string }>): SessionDelivery {
  const { images } = row;
  const content = saidIn(row.text);
  const worker = row.worker && { agent_id: row.worker.agent_id, model_id: row.worker.model_id, effort: row.worker.effort };
  if (files.length) return { ...lookOf(row), file_message: { content, images, worker, files: files.map(({ id, title }) => ({ id, title })) } };
  if (worker) return { ...lookOf(row), worker_message: { worker, content, images } };
  return images.length ? { ...lookOf(row), picture_message: { caption: content, images } } : { ...lookOf(row), content };
}

/** The conversations in the order in which their messages go. Words are there at once, a document can take its time. */
export function inOrder(rows: WaitingMessage[]): string[] {
  const withFiles = new Set(rows.filter((row) => documentsOf(row).length > 0).map((row) => row.sessionId));
  return [...new Set(rows.map((row) => row.sessionId))].sort((one, other) => Number(withFiles.has(one)) - Number(withFiles.has(other)));
}
