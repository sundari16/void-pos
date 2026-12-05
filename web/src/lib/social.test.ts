import { describe, expect, it } from "vitest";
import { createSocialApi } from "./socialApi";
import { countHashtags, outcomeText, previewFor, storefrontLink } from "./social";

describe("previewFor", () => {
  it("needs an image for Instagram but not for Facebook", () => {
    const ig = previewFor("instagram", "Dosa night", "");
    expect(ig.ok).toBe(false);
    expect(ig.problems.join(" ")).toMatch(/needs a picture/);
    expect(previewFor("facebook", "Dosa night", "").ok).toBe(true);
    expect(previewFor("instagram", "Dosa night", "https://x.example/a.jpg").ok).toBe(true);
  });

  it("counts characters and flags a caption over the Instagram limit", () => {
    const long = "x".repeat(2201);
    const ig = previewFor("instagram", long, "https://x.example/a.jpg");
    expect(ig.chars).toBe(2201);
    expect(ig.ok).toBe(false);
    expect(previewFor("facebook", long, "").ok).toBe(true);
  });

  it("flags more than 30 hashtags on Instagram only", () => {
    const text = "hi " + Array.from({ length: 31 }, (_, i) => `#t${i}`).join(" ");
    expect(countHashtags(text)).toBe(31);
    expect(previewFor("instagram", text, "https://x.example/a.jpg").ok).toBe(false);
    expect(previewFor("facebook", text, "").ok).toBe(true);
  });

  it("refuses a picture address that is not a web address and empty text", () => {
    expect(previewFor("facebook", "hi", "dosa.jpg").ok).toBe(false);
    expect(previewFor("facebook", "  ", "").ok).toBe(false);
  });
});

describe("helpers", () => {
  it("builds the storefront link", () => {
    expect(storefrontLink("https://shop.example/", "LOC1")).toBe("https://shop.example/order/LOC1");
  });

  it("never reads a log-only post as published", () => {
    expect(outcomeText({ status: "posted", poster: "log", error: null })).toMatch(/Nothing was published/);
    expect(outcomeText({ status: "posted", poster: "meta", error: null })).toBe("Published.");
    expect(outcomeText({ status: "failed", poster: "meta", error: "Token expired" })).toBe("Token expired");
  });
});

describe("createSocialApi", () => {
  it("sends the admin token to the venue's social routes", async () => {
    const seen: { url: string; init?: RequestInit }[] = [];
    const api = createSocialApi(
      "tok",
      "LOC1",
      async (url, init) => {
        seen.push({ url, init });
        return new Response(JSON.stringify([]), { status: 200 });
      },
      () => "http://api",
    );
    await api.posts("draft");
    expect(seen[0].url).toBe("http://api/admin/locations/LOC1/social/posts?status=draft");
    expect((seen[0].init?.headers as Record<string, string>).Authorization).toBe("Bearer tok");
  });

  it("turns a refusal into an ApiError with the server's words", async () => {
    const api = createSocialApi(
      "tok",
      "LOC1",
      async () => new Response(JSON.stringify({ detail: "an Instagram post needs an image", code: "invalid_social_post" }), { status: 422 }),
      () => "http://api",
    );
    await expect(api.postNow("P1")).rejects.toMatchObject({ status: 422, detail: "an Instagram post needs an image" });
  });
});
