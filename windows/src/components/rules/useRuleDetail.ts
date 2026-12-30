import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError } from "../../api/client";
import { app, onHelperEvent, useApp } from "../../state/app";
import { confirmed } from "../SureModal";
import { LIMITS, readDetail, readMutation, readRun, ruleProblem, WORDS, type RuleDecision, type RuleDetail, type RuleRun, type RuleSecret } from "./model";
import { switchRule } from "./useRules";

export interface OpenRule {
  id: string;
  rule: RuleDetail | null;
  runs: RuleRun[];
  hasMore: boolean;
  isReachable: boolean;
  isLoading: boolean;
  isLoadingRuns: boolean;
  isBusy: boolean;
  /** Its file is gone, so that only reading again helps. */
  isFileMissing: boolean;
  problem: string | null;
  secret: RuleSecret | null;
  load: () => Promise<void>;
  loadMore: () => Promise<void>;
  setEnabled: (enabled: boolean) => Promise<void>;
  runNow: () => Promise<void>;
  decide: (step: { id: string; payloadHash: string | null }, decision: RuleDecision) => Promise<boolean>;
  rotateSecret: () => Promise<void>;
  remove: (removesFile: boolean) => Promise<boolean>;
  forgetSecret: () => void;
}

export interface FreshRule {
  rule: RuleDetail;
  secret: RuleSecret | null;
}

/** Answers what a step of a rule waits for. Without the hash of what it would do, nothing is allowed. */
export function decideStep(ruleID: string, step: { id: string; payloadHash: string | null }, decision: RuleDecision): Promise<Record<string, unknown>> {
  if (decision === "allow" && !step.payloadHash) return Promise.reject(new ApiError("Approval hash is missing, so nothing was allowed."));
  return api.decideRuleStep(ruleID, step.id, { decision, payload_sha256: step.payloadHash ?? "" });
}

/** One rule with its runs, as `RuleDetailModel` keeps it. `fresh` is what saving it answered. */
export function useRuleDetail(id: string | null, fresh: FreshRule | null): OpenRule | null {
  const isReachable = useApp((state) => state.isConnected || !state.hasLoaded);
  const [rule, setRule] = useState<RuleDetail | null>(null);
  const [runs, setRuns] = useState<RuleRun[]>([]);
  const [hasMore, setHasMore] = useState(false);
  const [isLoading, setIsLoading] = useState(false);
  const [isLoadingRuns, setIsLoadingRuns] = useState(false);
  const [isBusy, setIsBusy] = useState(false);
  const [isFileMissing, setIsFileMissing] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [secret, setSecret] = useState<RuleSecret | null>(null);
  const turn = useRef(0);

  const loadRuns = useCallback(async (rule: string, offset: number, mine: number) => {
    setIsLoadingRuns(true);
    try {
      const answer = await api.getRuleRuns(rule, { limit: LIMITS.history, offset });
      if (mine !== turn.current) return;
      const page = (Array.isArray(answer.runs) ? answer.runs : []).map(readRun);
      setRuns((now) => (offset ? [...now, ...page.filter((run) => !now.some((one) => one.id === run.id))] : page));
      setHasMore(typeof answer.has_more === "boolean" ? answer.has_more : offset + page.length < Number(answer.total ?? 0));
    } catch (error) {
      if (mine === turn.current) setProblem(ruleProblem(error));
    } finally {
      if (mine === turn.current) setIsLoadingRuns(false);
    }
  }, []);

  const read = useCallback(
    async (isQuiet: boolean) => {
      if (!id) return;
      const mine = (turn.current += 1);
      if (!isQuiet) {
        setIsLoading(true);
        setProblem(null);
      }
      try {
        const detail = readDetail(await api.getRule(id));
        if (mine !== turn.current) return;
        setRule(detail);
        setIsFileMissing(false);
        await loadRuns(id, 0, mine);
      } catch (error) {
        if (mine !== turn.current) return;
        setIsFileMissing(error instanceof ApiError && error.status === 404);
        setProblem(app.get().isConnected ? ruleProblem(error) : WORDS.notReachable);
      } finally {
        if (mine === turn.current) setIsLoading(false);
      }
    },
    [id, loadRuns]
  );
  const load = useCallback(() => read(false), [read]);

  useEffect(() => {
    const known = fresh?.rule.id === id ? fresh : null;
    setRule(known?.rule ?? null);
    setSecret(known?.secret ?? null);
    setRuns([]);
    setHasMore(false);
    setProblem(null);
    setIsFileMissing(false);
    if (!id) return;
    void load();
    let later = 0;
    const stop = onHelperEvent((type, raw) => {
      if (!/^rules?_/.test(type) || !raw.includes(id)) return;
      window.clearTimeout(later);
      later = window.setTimeout(() => void read(true), 300);
    });
    return () => {
      turn.current += 1;
      window.clearTimeout(later);
      stop();
    };
  }, [fresh, id, load, read]);

  const during = async <T,>(work: () => Promise<T>): Promise<T | undefined> => {
    if (isBusy) return undefined;
    setIsBusy(true);
    setProblem(null);
    try {
      return await work();
    } catch (error) {
      setProblem(ruleProblem(error));
      return undefined;
    } finally {
      setIsBusy(false);
    }
  };

  if (!id) return null;
  const path = `/api/rules/${id}`;
  return {
    id,
    rule,
    runs,
    hasMore,
    isReachable,
    isLoading,
    isLoadingRuns,
    isBusy,
    isFileMissing,
    problem,
    secret,
    load,
    loadMore: () => loadRuns(id, runs.length, turn.current),
    setEnabled: async (enabled) => {
      if (!rule) return;
      const answer = await during(() => switchRule(rule, enabled));
      if (answer) setRule(readMutation(answer).rule);
    },
    runNow: async () => {
      const answer = await during(() => confirmed({ title: "Run rule?", confirmLabel: "Run rule", check: { method: "POST", path: `${path}/run`, body: { confirm: true } } }, (code) => api.runRule(id, code)));
      if (answer?.run) setRule((now) => now && { ...now, activeRun: readRun(answer.run) });
    },
    decide: async (step, decision) => {
      const answer = await during(() => decideStep(id, step, decision));
      if (answer) await load();
      return answer !== undefined;
    },
    rotateSecret: async () => {
      const answer = await during(() => confirmed({ title: "Replace key?", confirmLabel: "Replace key", check: { method: "POST", path: `${path}/hook/rotate` } }, (code) => api.rotateRuleHook(id, code)));
      if (!answer) return;
      const hookURL = typeof answer.hook_url === "string" ? answer.hook_url : (rule?.hookURL ?? null);
      setRule((now) => now && { ...now, hookURL });
      if (typeof answer.webhook_secret === "string" && answer.webhook_secret) setSecret({ hookURL, secret: answer.webhook_secret });
    },
    remove: async (removesFile) => {
      const body = { confirm: true, remove_file: removesFile };
      const answer = await during(() =>
        confirmed({ title: "Delete rule?", confirmLabel: "Delete rule", destructive: true, check: { method: "DELETE", path, body } }, (code) => api.deleteRule(id, { ...body, sureCode: code }))
      );
      return answer?.deleted === true;
    },
    forgetSecret: () => setSecret(null),
  };
}
