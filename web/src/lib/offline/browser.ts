// The browser pieces the offline layer is handed, each safe to ask for during server
// rendering (where there is no window): they answer "not here" instead of throwing.

import type { OfflineDeps } from "./offlineTill";

/** The browser's IndexedDB; undefined on the server, or where the browser has none. */
export function browserIndexedDB(): IDBFactory | undefined {
  try {
    return typeof indexedDB === "undefined" ? undefined : indexedDB;
  } catch {
    return undefined; // storage blocked by policy
  }
}

/** One sync at a time across the tabs of one till, where the browser has Web Locks. A tab
 *  that finds another one syncing skips its turn (the answer is null). */
export function tabLock(deviceId: string): OfflineDeps["lock"] {
  if (typeof navigator === "undefined" || !navigator.locks) return undefined;
  const locks = navigator.locks;
  return <T>(task: () => Promise<T>): Promise<T | null> =>
    locks.request(`voidpos-sync-${deviceId}`, { ifAvailable: true }, (lock) =>
      lock ? task() : null,
    ) as Promise<T | null>;
}
