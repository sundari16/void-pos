// Kitchen stations: the calls for the kitchen screen's station picker and the back office's
// Kitchen page, and the pick remembered on a device. Kept out of api.ts and adminApi.ts.

import { ApiError } from "./api";
import { apiBase } from "./config";
import type { CommandIn, KitchenTicket, ReadyResponse } from "./types";

export interface Station {
  id: string;
  location_id: string;
  name: string;
  printer_host: string | null;
  printer_port: number | null;
  is_default: boolean;
  has_printer: boolean;
}

/** A menu category and the station it goes to; null means the default station. */
export interface StationCategory {
  category: string;
  station_id: string | null;
  on_menu: boolean;
}

export interface StationsOverview {
  stations: Station[];
  categories: StationCategory[];
  default_port: number;
}

export interface StationIn {
  name: string;
  printer_host?: string | null;
  printer_port?: number | null;
  is_default?: boolean;
}

export type StationPatch = Partial<StationIn>;

type Fetch = (input: string, init?: RequestInit) => Promise<Response>;

export function createStationsApi(
  token: string,
  fetchImpl: Fetch = (input, init) => fetch(input, init),
  base = () => apiBase(),
) {
  async function request<T>(path: string, method = "GET", body?: unknown): Promise<T> {
    const headers: Record<string, string> = { Authorization: `Bearer ${token}` };
    if (body !== undefined) headers["Content-Type"] = "application/json";
    let res: Response;
    try {
      res = await fetchImpl(`${base()}${path}`, {
        method,
        headers,
        body: body === undefined ? undefined : JSON.stringify(body),
      });
    } catch {
      throw new ApiError(0, "network_error", `can't reach the server at ${base()}`);
    }
    if (!res.ok) {
      try {
        const b = (await res.json()) as Record<string, unknown>;
        const detail = typeof b.detail === "string" ? b.detail : JSON.stringify(b);
        const code = typeof b.code === "string" ? b.code : `http_${res.status}`;
        throw new ApiError(res.status, code, detail, b);
      } catch (err) {
        if (err instanceof ApiError) throw err;
        throw new ApiError(res.status, `http_${res.status}`, res.statusText || "request failed");
      }
    }
    return res.status === 204 ? (undefined as T) : ((await res.json()) as T);
  }
  const enc = encodeURIComponent;

  return {
    // --- the kitchen screen (a paired till's token) ---------------------------------
    screenStations(locationId: string): Promise<Station[]> {
      return request(`/locations/${enc(locationId)}/kitchen/stations`);
    },
    stationKitchen(locationId: string, stationId: string): Promise<KitchenTicket[]> {
      return request(`/locations/${enc(locationId)}/kitchen/stations/${enc(stationId)}`);
    },
    stationReady(orderId: string, stationId: string, body: CommandIn): Promise<ReadyResponse> {
      return request(`/orders/${enc(orderId)}/stations/${enc(stationId)}/ready`, "POST", body);
    },

    // --- the back office (the admin token) ------------------------------------------
    overview(locationId: string): Promise<StationsOverview> {
      return request(`/admin/locations/${enc(locationId)}/kitchen-stations`);
    },
    addStation(locationId: string, body: StationIn): Promise<Station> {
      return request(`/admin/locations/${enc(locationId)}/kitchen-stations`, "POST", body);
    },
    updateStation(stationId: string, body: StationPatch): Promise<Station> {
      return request(`/admin/kitchen-stations/${enc(stationId)}`, "PATCH", body);
    },
    removeStation(stationId: string): Promise<void> {
      return request(`/admin/kitchen-stations/${enc(stationId)}`, "DELETE");
    },
    assignCategory(
      locationId: string,
      category: string,
      stationId: string | null,
    ): Promise<StationsOverview> {
      return request(`/admin/locations/${enc(locationId)}/kitchen-station-categories`, "PUT", {
        category,
        station_id: stationId,
      });
    },
    printTest(stationId: string): Promise<{ station_id: string; ticket_bytes: number }> {
      return request(`/admin/kitchen-stations/${enc(stationId)}/print-test`, "POST");
    },
  };
}

export type StationsApi = ReturnType<typeof createStationsApi>;

/** The kitchen screen's pick: every station, or one. */
export const ALL_STATIONS = "all";

const KEY = "voidpos.kitchenStation";

interface Store {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
}

/** The station this device last picked, or "all" when none was, or it has since been removed. */
export function savedStation(store: Store | null, locationId: string, stations: Station[]): string {
  const id = store?.getItem(`${KEY}.${locationId}`);
  return id && stations.some((s) => s.id === id) ? id : ALL_STATIONS;
}

export function saveStation(store: Store | null, locationId: string, choice: string): void {
  store?.setItem(`${KEY}.${locationId}`, choice);
}
