/** `NightPowerPolicy`: only on power, for work that goes on, for a phone that may call, and for the night. */
export function staysAwake(now: { onPower: boolean; works: boolean; phoneMayCall: boolean; night: { wants: boolean; shift: string | null } | null }): boolean {
  if (!now.onPower) return false;
  if (now.works || now.phoneMayCall) return true;
  return Boolean(now.night?.wants) && (!now.night?.shift || now.night.shift === "running");
}
