import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError } from "../api/client";
import { getOpenAtLogin } from "../api/native";
import { useEvery } from "../components/settings/helper";
import type { DeviceInfo } from "../components/settings/shared";
import type { PlaceDevice } from "../components/settings/wire";
import { app, useApp, wordsOf } from "../state/app";
import type { DeviceRights, PairingKind } from "../types/hypergravity";

/** One attempt to let a device in. Another choice begins another one. */
interface Round {
  kind: PairingKind;
  rights: DeviceRights;
  number: number;
}

/** One's own phone may do everything. Another computer begins with looking, as in the helper. */
const usualRights = (kind: PairingKind): DeviceRights => (kind === "phone" ? "all" : "look");

/**
 * The window itself is the question whether a device may come in. It says what the device may do,
 * and the code is worth nothing once the window is closed. So it answers the helper's question
 * about full access, and no second sheet opens on top.
 */
async function makeCode({ kind, rights }: Round) {
  try {
    return await api.createPairingCode({ kind, rights });
  } catch (error) {
    const code = error instanceof ApiError ? error.sure?.code : undefined;
    if (!code) throw error;
    return api.createPairingCode({ kind, rights }, code);
  }
}

const forgetCodes = () => api.cancelPairing().catch(() => {});

/** A code that is there at once and does not run out while the window is open, and the device that came in with it. */
export function usePairing() {
  const isConnected = useApp((state) => state.isConnected);
  const [round, setRound] = useState<Round>({ kind: "phone", rights: "all", number: 0 });
  const [link, setLink] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [arrived, setArrived] = useState<PlaceDevice | null>(null);
  const [hadBefore, setHadBefore] = useState(false);
  /** The switch stays where it is after it was used. */
  const [offersLogin, setOffersLogin] = useState(false);
  /** The devices that were here before this round. */
  const known = useRef<Set<string> | null>(null);
  /** A link was taken along and may be opened on the device after this window has closed. */
  const isElsewhere = useRef(false);

  const begin = (kind: PairingKind, rights: DeviceRights) => {
    known.current = null;
    isElsewhere.current = false;
    setLink(null);
    setProblem(null);
    setArrived(null);
    setRound(({ number }) => ({ kind, rights, number: number + 1 }));
  };

  const look = useCallback(async () => {
    const { devices, paired_before } = await api.getDevicesInfo();
    app.set({ devices: devices as DeviceInfo[] });
    setHadBefore(paired_before === true);
    if (!known.current) {
      known.current = new Set(devices.map(({ id }) => id));
      return;
    }
    const found = devices.find(({ id }) => !known.current?.has(id));
    if (!found) return;
    setArrived(found as PlaceDevice);
    setLink(null);
    setProblem(null);
  }, []);
  useEvery(isConnected && !arrived ? 2000 : null, () => look().catch(() => {}));

  // A new code well before the time of this one is over. The one before it stays good, since
  // somebody may be scanning it right now.
  const hasArrived = arrived !== null;
  useEffect(() => {
    if (!isConnected || hasArrived) return;
    let isOver = false;
    let timer = 0;
    void (async () => {
      await look().catch(() => {});
      // A code of the round before may allow something else.
      if (round.number > 0 && !isOver) await forgetCodes();
      while (!isOver) {
        let pause = 3;
        try {
          const code = await makeCode(round);
          if (isOver) return;
          setLink(code.pairing_uri);
          setProblem(null);
          pause = Math.max(3, code.seconds / 2);
        } catch (error) {
          if (isOver) return;
          setLink(null);
          setProblem(wordsOf(error));
        }
        await new Promise((done) => {
          timer = window.setTimeout(done, pause * 1000);
        });
      }
    })();
    return () => {
      isOver = true;
      window.clearTimeout(timer);
    };
  }, [round, isConnected, hasArrived, look]);

  // While the helper is away its codes are gone too.
  useEffect(() => {
    if (isConnected || hasArrived) return;
    known.current = null;
    setLink(null);
  }, [isConnected, hasArrived]);

  // The code on the screen has done its work.
  useEffect(() => {
    if (!hasArrived) return;
    void forgetCodes();
    void getOpenAtLogin().then(({ isOn }) => setOffersLogin(!isOn), () => {});
  }, [hasArrived]);

  return {
    ...round, link, problem, arrived, hadBefore, offersLogin,
    pair: (kind: PairingKind) => begin(kind, usualRights(kind)),
    allow: (rights: DeviceRights) => rights !== round.rights && begin(round.kind, rights),
    pairAnother: () => begin(round.kind, round.rights),
    tookLink: () => {
      isElsewhere.current = true;
    },
    /** Nobody sees the code any longer. */
    end: async () => {
      if (!isElsewhere.current) await Promise.race([forgetCodes(), new Promise((done) => window.setTimeout(done, 1000))]);
    },
  };
}
