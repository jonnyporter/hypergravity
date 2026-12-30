import type { PairedDevice } from "../../types/hypergravity";

export type DeviceInfo = PairedDevice & {
  allow_terminal?: boolean;
  stream_windows?: boolean;
  [key: string]: unknown;
};

export async function copyToClipboard(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}
