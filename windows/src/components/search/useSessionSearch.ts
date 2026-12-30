import { useEffect, useMemo, useState } from "react";
import { api } from "../../api/client";
import { app, useApp, wordsOf } from "../../state/app";
import type { SessionSummary } from "../../types/hypergravity";
import { localHits, mergedHits, readAnswer, type SessionAnswer, type SessionHit } from "./hits";

const MOST_BYTES = 500;
const NONE: SessionAnswer = { hits: [], hasMore: false, isIndexing: false };

export interface SessionSearch extends SessionAnswer {
  isSearching: boolean;
  /** It takes long enough to say so. */
  showsSearching: boolean;
  problem: string | null;
}

/** As much as the helper takes, without half a letter at the end. */
function clamped(query: string): string {
  const letters = new TextEncoder();
  let text = "";
  let size = 0;
  for (const letter of query.trim()) {
    size += letters.encode(letter).length;
    if (size > MOST_BYTES) break;
    text += letter;
  }
  return text;
}

/** What is known here shows at once. What the helper finds in branches, files and messages takes its place. */
export function useSessionSearch(query: string, known: SessionSummary[]): SessionSearch {
  const isConnected = useApp((state) => state.isConnected);
  const [answer, setAnswer] = useState(NONE);
  const [problem, setProblem] = useState<string | null>(null);
  const [state, setState] = useState<"idle" | "searching" | "slow">("idle");

  useEffect(() => {
    const words = clamped(query);
    setAnswer(NONE);
    setProblem(null);
    setState(words && isConnected ? "searching" : "idle");
    if (!words || !isConnected) return;
    let isOver = false;
    let slow = 0;
    const timer = window.setTimeout(() => {
      slow = window.setTimeout(() => setState("slow"), 200);
      api
        .searchSessions(words, { limit: 40 })
        .then(
          (reply) => !isOver && setAnswer(readAnswer(reply)),
          (error) => !isOver && app.get().isConnected && setProblem(wordsOf(error))
        )
        .finally(() => {
          window.clearTimeout(slow);
          if (!isOver) setState("idle");
        });
    }, 120);
    return () => {
      isOver = true;
      window.clearTimeout(timer);
      window.clearTimeout(slow);
    };
  }, [query, isConnected]);

  const hits: SessionHit[] = useMemo(() => (answer.hits.length ? mergedHits(answer.hits, known, query) : localHits(known, query)), [answer, known, query]);
  return { ...answer, hits, isSearching: state !== "idle", showsSearching: state === "slow", problem };
}
