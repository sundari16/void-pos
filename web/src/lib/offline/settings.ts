// The per-till switch for offline working, kept on this device (localStorage).
//
// OFF unless staff turn it on. While it is off nothing is stored here at all and the till
// behaves exactly as it did before offline working existed.

import type { KeyValueStore } from "../till";

export const OFFLINE_KEY = "voidpos:offline-working:v1";

export function offlineEnabled(store: KeyValueStore | null): boolean {
  try {
    return store?.getItem(OFFLINE_KEY) === "on";
  } catch {
    return false; // storage blocked: offline working can't be on
  }
}

export function setOfflineEnabled(store: KeyValueStore, on: boolean): void {
  if (on) store.setItem(OFFLINE_KEY, "on");
  else store.removeItem(OFFLINE_KEY);
}
