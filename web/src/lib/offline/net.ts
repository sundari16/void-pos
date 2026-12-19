// The web till's API clients for the order screen and the sync loop.
//
// `tillApi` is the ordinary client (lib/api.ts). Only while offline working is switched on
// does it put a time limit on each request, so a server that has gone away makes the till
// switch to working offline within seconds instead of hanging; with the switch off it is
// plain fetch, exactly as before. `syncApi` carries the sync loop's batches, which only run
// while offline working is on, with a longer limit.

import { createApi } from "../api";
import { browserStore } from "../till";
import { REQUEST_TIMEOUT_MS, SYNC_TIMEOUT_MS, timedFetch } from "./reach";
import { offlineEnabled } from "./settings";

export const tillApi = createApi(
  timedFetch(() => (offlineEnabled(browserStore()) ? REQUEST_TIMEOUT_MS : null)),
);

export const syncApi = createApi(timedFetch(() => SYNC_TIMEOUT_MS));
