/** Is there while Slingshot is on, so that the tray panel can offer to stop it. */
export const SLINGSHOT_KEY = "hypergravity.slingshot";

/** The main window takes the mark away as the app starts, since a Slingshot that ended with the app leaves it behind. */
export function showSlingshotIsOn(isOn: boolean): void {
  if (isOn === (window.localStorage.getItem(SLINGSHOT_KEY) !== null)) return;
  if (isOn) window.localStorage.setItem(SLINGSHOT_KEY, "1");
  else window.localStorage.removeItem(SLINGSHOT_KEY);
}
