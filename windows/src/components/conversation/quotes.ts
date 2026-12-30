import { editDraft, readDraft } from "../composer/draft";

/** Words out of a message that the next one is about. They travel in the text, so that every agent can read them. */
export interface Quote {
  message: string;
  words: string;
}

const HEAD = /^> \[message ([\w-]{1,128})\]$/;

export function quotesIn(text: string): Quote[] {
  if (!text.includes("> [message ")) return [];
  const lines = readDraft(text).prompt.split("\n");
  return lines.flatMap((line, index) => {
    const message = HEAD.exec(line)?.[1];
    return message && lines[index + 1]?.startsWith("> ") ? [{ message, words: lines[index + 1].slice(2) }] : [];
  });
}

export const withQuote = (draft: string, { message, words }: Quote): string =>
  editDraft(draft, ({ prompt }) => ({ prompt: `${prompt ? `${prompt}\n\n` : ""}> [message ${message}]\n${words.split("\n").map((line) => `> ${line}`).join("\n")}\n\n` }));
