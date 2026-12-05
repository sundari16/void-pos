import { describe, expect, it } from "vitest";
import { ALL_STATIONS, createStationsApi, saveStation, savedStation, type Station } from "./stations";

const station = (id: string): Station => ({
  id,
  location_id: "L1",
  name: id,
  printer_host: null,
  printer_port: null,
  is_default: false,
  has_printer: false,
});

function memory() {
  const data = new Map<string, string>();
  return { getItem: (k: string) => data.get(k) ?? null, setItem: (k: string, v: string) => void data.set(k, v) };
}

describe("remembered station", () => {
  it("is all stations until one is picked", () => {
    expect(savedStation(memory(), "L1", [station("a")])).toBe(ALL_STATIONS);
    expect(savedStation(null, "L1", [])).toBe(ALL_STATIONS);
  });

  it("comes back for the same venue, and not for another", () => {
    const store = memory();
    saveStation(store, "L1", "a");
    expect(savedStation(store, "L1", [station("a"), station("b")])).toBe("a");
    expect(savedStation(store, "L2", [station("a")])).toBe(ALL_STATIONS);
  });

  it("falls back to all stations when the station was removed", () => {
    const store = memory();
    saveStation(store, "L1", "gone");
    expect(savedStation(store, "L1", [station("a")])).toBe(ALL_STATIONS);
  });
});

describe("stations api", () => {
  it("sends the token and the venue's path", async () => {
    const calls: Array<[string, RequestInit | undefined]> = [];
    const api = createStationsApi(
      "tok",
      async (url, init) => {
        calls.push([url, init]);
        return new Response("[]", { status: 200 });
      },
      () => "http://x",
    );
    await api.screenStations("L1");
    expect(calls[0][0]).toBe("http://x/locations/L1/kitchen/stations");
    expect((calls[0][1]?.headers as Record<string, string>).Authorization).toBe("Bearer tok");
  });

  it("raises the server's code and message", async () => {
    const api = createStationsApi(
      "tok",
      async () => new Response(JSON.stringify({ detail: "no", code: "station_exists" }), { status: 409 }),
      () => "http://x",
    );
    await expect(api.addStation("L1", { name: "Grill" })).rejects.toMatchObject({
      code: "station_exists",
      detail: "no",
    });
  });
});
