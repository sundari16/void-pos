import { describe, expect, it } from "vitest";
import {
  audienceText,
  audienceValue,
  confirmText,
  createMarketingApi,
  createUnsubscribeApi,
  smsParts,
} from "./marketing";

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

describe("marketing api", () => {
  it("sends the admin token and the audience", async () => {
    const calls: Array<{ url: string; init?: RequestInit }> = [];
    const api = createMarketingApi(
      "tok",
      async (url, init) => {
        calls.push({ url, init });
        return json(200, { count: 3 });
      },
      () => "",
    );
    await api.preview({
      location_id: "L",
      channel: "sms",
      subject: null,
      body: "Hi",
      audience_kind: "lapsed",
      audience_value: 30,
    });
    expect(calls[0].url).toBe("/marketing/preview");
    expect((calls[0].init?.headers as Record<string, string>).Authorization).toBe("Bearer tok");
    expect(JSON.parse(calls[0].init?.body as string).audience_kind).toBe("lapsed");
  });

  it("saves a new draft with POST and a saved one with PUT", async () => {
    const methods: string[] = [];
    const api = createMarketingApi("t", async (_u, init) => {
      methods.push(init?.method ?? "");
      return json(200, {});
    }, () => "");
    const body = {
      location_id: "L",
      channel: "email" as const,
      subject: "S",
      body: "B",
      audience_kind: "all" as const,
      audience_value: null,
    };
    await api.saveDraft(body);
    await api.saveDraft(body, "C1");
    expect(methods).toEqual(["POST", "PUT"]);
  });

  it("raises the server's message", async () => {
    const api = createMarketingApi("t", async () => json(409, { detail: "no", code: "audience_changed" }), () => "");
    await expect(api.send("C", 3)).rejects.toMatchObject({ code: "audience_changed", detail: "no" });
  });

  it("the unsubscribe calls carry no token header", async () => {
    let init: RequestInit | undefined;
    const api = createUnsubscribeApi(async (_u, i) => {
      init = i;
      return json(200, { business_name: "X", subscribed: false });
    }, () => "");
    await api.unsubscribe("abc");
    expect((init?.headers as Record<string, string>).Authorization).toBeUndefined();
    expect(init?.method).toBe("POST");
  });
});

describe("wording", () => {
  it("reads the audience back", () => {
    expect(audienceText("all", null)).toBe("everyone who opted in");
    expect(audienceText("lapsed", 30)).toContain("30 days");
  });

  it("accepts only whole numbers of 1 or more", () => {
    expect(audienceValue("all", "")).toBeNull();
    expect(audienceValue("lapsed", " 30 ")).toBe(30);
    expect(audienceValue("lapsed", "0")).toBeNull();
    expect(audienceValue("lapsed", "2.5")).toBeNull();
    expect(audienceValue("min_orders", "abc")).toBeNull();
  });

  it("says plainly when nothing is really sent", () => {
    const log = { mode: "log", real: false, problem: null };
    expect(confirmText(12, "sms", log)).toMatch(/12 people/);
    expect(confirmText(12, "sms", log)).toMatch(/nothing is really sent/);
    const real = { mode: "twilio", real: true, problem: null };
    expect(confirmText(1, "email", real)).toMatch(/real email to 1 person/);
  });

  it("counts text message parts", () => {
    expect(smsParts(0)).toBe(0);
    expect(smsParts(160)).toBe(1);
    expect(smsParts(161)).toBe(2);
  });
});
