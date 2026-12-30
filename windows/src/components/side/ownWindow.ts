import { useEffect } from "react";
import { startApp } from "../../state/app";
import { listenToKeys, loadKeymap } from "../../state/keymap";
import { useWindowKeys } from "../../windows/smallWindow";
import "../../styles/window.css";

/** A window beside the main one: it knows the sessions, hears the keys of the app and closes with Ctrl+W. */
export function useOwnWindow(): void {
  useEffect(startApp, []);
  useEffect(() => {
    void loadKeymap();
    return listenToKeys();
  }, []);
  useWindowKeys();
}
