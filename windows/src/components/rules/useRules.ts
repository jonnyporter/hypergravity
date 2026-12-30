import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../../api/client";
import { app, onHelperEvent, refreshSoon, useApp } from "../../state/app";
import { confirmed, type SureCall } from "../SureModal";
import { readMutation, readOverview, ruleProblem, WORDS, type Overview, type RuleDetail, type RuleSummary, type Suggestion } from "./model";

const NOTHING: Overview = { rules: [], waiting: [], suggestions: [], pausedAll: false, diskPaused: false };

/** The last answer, so that the page does not start empty each time it is opened. */
let known: Overview | null = null;

export interface RulesList {
  overview: Overview;
  hasLoaded: boolean;
  isReachable: boolean;
  problem: string | null;
  /** The rule file that the problem is about. */
  problemFile: RuleSummary | null;
  isBusy: (id: string) => boolean;
  load: () => Promise<void>;
  setPausedAll: (paused: boolean) => Promise<void>;
  /** Tells whether the rule is to be opened, because its file changed. */
  setEnabled: (rule: RuleSummary, enabled: boolean) => Promise<boolean>;
  snooze: (item: Suggestion) => Promise<boolean>;
  never: (item: Suggestion) => Promise<boolean>;
  accept: (item: Suggestion, sentence: string) => Promise<boolean>;
}

/** The rules of this PC, as `RulesListModel` keeps them. A switch moves at once and goes back if the helper refuses. */
export function useRules(): RulesList {
  const [overview, setOverview] = useState(known ?? NOTHING);
  const [hasLoaded, setHasLoaded] = useState(known !== null);
  const isConnected = useApp((state) => state.isConnected);
  const isReachable = useApp((state) => state.isConnected || !state.hasLoaded);
  const [problem, setProblem] = useState<string | null>(null);
  const [problemFile, setProblemFile] = useState<RuleSummary | null>(null);
  const [busy, setBusy] = useState<ReadonlySet<string>>(new Set());
  const turn = useRef(0);

  const put = useCallback((change: (now: Overview) => Overview) => {
    turn.current += 1;
    setOverview((now) => (known = change(now)));
  }, []);

  const load = useCallback(async () => {
    const mine = (turn.current += 1);
    try {
      const answer = readOverview(await api.getRules());
      if (mine !== turn.current) return;
      known = answer;
      setOverview(answer);
      setHasLoaded(true);
      setProblem(null);
      setProblemFile(null);
    } catch (error) {
      if (mine === turn.current) setProblem(app.get().isConnected ? ruleProblem(error) : WORDS.notReachable);
    }
  }, []);

  useEffect(() => {
    if (isConnected) void load();
  }, [isConnected, load]);

  useEffect(() => {
    let later = 0;
    const stop = onHelperEvent((type) => {
      if (!/^rules?_/.test(type)) return;
      window.clearTimeout(later);
      later = window.setTimeout(() => void load(), 300);
    });
    return () => {
      window.clearTimeout(later);
      stop();
    };
  }, [load]);

  const during = useCallback(async <T,>(id: string, work: () => Promise<T>): Promise<T | undefined> => {
    setBusy((now) => new Set(now).add(id));
    setProblem(null);
    setProblemFile(null);
    try {
      return await work();
    } catch (error) {
      setProblem(ruleProblem(error));
      throw error;
    } finally {
      setBusy((now) => new Set([...now].filter((one) => one !== id)));
      refreshSoon();
    }
  }, []);

  const setPausedAll = async (paused: boolean) => {
    const before = overview.pausedAll;
    put((now) => ({ ...now, pausedAll: paused }));
    const body = { paused };
    try {
      const answer = await during("all", () =>
        paused
          ? api.pauseAllRules(true)
          : confirmed({ title: "Turn on rule?", confirmLabel: "Turn on rule", check: { method: "POST", path: "/api/rules/pause-all", body } }, (code) => api.pauseAllRules(false, code))
      );
      put((now) => (answer ? { ...now, pausedAll: answer.paused_all === true, diskPaused: answer.disk_paused === true } : { ...now, pausedAll: before }));
    } catch {
      put((now) => ({ ...now, pausedAll: before }));
    }
  };

  const setEnabled = async (rule: RuleSummary, enabled: boolean) => {
    const putRule = (next: RuleSummary) => put((now) => ({ ...now, rules: now.rules.map((one) => (one.id === rule.id ? next : one)) }));
    putRule({ ...rule, enabled, pausedReason: enabled ? null : rule.pausedReason });
    try {
      const answer = await during(rule.id, () => switchRule(rule, enabled));
      const now = answer && readMutation(answer).rule;
      putRule(now ? { ...rule, enabled: now.enabled, enabledHash: now.enabledHash, currentHash: now.currentHash, pausedReason: now.pausedReason } : rule);
      return now?.pausedReason === "file_changed";
    } catch {
      putRule(rule);
      setProblemFile(rule);
      return rule.pausedReason === "file_changed";
    }
  };

  const take = async (item: Suggestion, work: () => Promise<unknown>) => {
    const at = overview.suggestions.findIndex((one) => one.id === item.id);
    const putBack = () => put((now) => ({ ...now, suggestions: [...now.suggestions.slice(0, at), item, ...now.suggestions.slice(at)] }));
    put((now) => ({ ...now, suggestions: now.suggestions.filter((one) => one.id !== item.id) }));
    try {
      await during(item.id, work);
      return true;
    } catch {
      putBack();
      return false;
    }
  };

  const accept = async (item: Suggestion, sentence: string) => {
    const payload = { confirm: true, expected_hash: item.currentHash, sentence, enable: false };
    try {
      const answer = await during(item.id, () =>
        confirmed({ title: "Create rule?", confirmLabel: "Create rule", check: { method: "POST", path: `/api/rules/suggestions/${item.id}/accept`, body: payload } }, (code) =>
          api.acceptRuleSuggestion(item.id, payload, code)
        )
      );
      if (!answer) return false;
      await load();
      return true;
    } catch {
      return false;
    }
  };

  return {
    overview,
    hasLoaded,
    isReachable,
    problem,
    problemFile,
    isBusy: (id) => busy.has(id),
    load,
    setPausedAll,
    setEnabled,
    snooze: (item) => take(item, () => api.snoozeRuleSuggestion(item.id)),
    never: (item) => take(item, () => api.neverRuleSuggestion(item.id)),
    accept,
  };
}

/** Turning a rule on is asked about first, turning it off is not. */
export function switchRule(rule: Pick<RuleDetail | RuleSummary, "id" | "currentHash" | "enabledHash">, enabled: boolean): Promise<Record<string, unknown> | undefined> {
  const hash = rule.currentHash ?? rule.enabledHash;
  if (!enabled) return api.enableRule(rule.id, false, hash);
  const check: SureCall = { method: "POST", path: `/api/rules/${rule.id}/enable`, body: { enabled: true, expected_hash: hash } };
  return confirmed({ title: "Turn on rule?", confirmLabel: "Turn on rule", check }, (code) => api.enableRule(rule.id, true, hash, code));
}
