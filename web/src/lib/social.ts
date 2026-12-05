// Pure helpers for the Social page: what each network accepts, how a post will read, and
// the labels. No React, no fetch; unit tested in social.test.ts.

import type { PostStatus, SocialNetwork, SocialTheme, SocialTone } from "./socialApi";

export const INSTAGRAM_CAPTION_MAX = 2200;
export const INSTAGRAM_HASHTAG_MAX = 30;
export const INSTAGRAM_MENTION_MAX = 20;
export const FACEBOOK_TEXT_MAX = 63206;

export const NETWORK_NAMES: Record<SocialNetwork, string> = {
  facebook: "Facebook",
  instagram: "Instagram",
};

export const THEMES: { value: SocialTheme; label: string; needs: "dish" | "details" | "none" }[] = [
  { value: "dish", label: "A dish from the menu", needs: "dish" },
  { value: "new_dish", label: "New dish", needs: "dish" },
  { value: "todays_special", label: "Today's special", needs: "dish" },
  { value: "weekend_offer", label: "Weekend offer", needs: "details" },
  { value: "holiday_hours", label: "Holiday hours", needs: "details" },
  { value: "order_online", label: "Order online", needs: "none" },
];

export const TONES: { value: SocialTone; label: string }[] = [
  { value: "friendly", label: "Friendly" },
  { value: "punchy", label: "Short and punchy" },
  { value: "festive", label: "Festive" },
];

export const STATUS_LABELS: Record<PostStatus, string> = {
  draft: "Draft",
  posted: "Posted",
  failed: "Failed",
};

/** The address of the venue's online ordering page, e.g. https://shop.example/order/<id>. */
export function storefrontLink(origin: string, locationId: string): string {
  return `${origin.replace(/\/+$/, "")}/order/${encodeURIComponent(locationId)}`;
}

export function countHashtags(text: string): number {
  return (text.match(/(?<![\p{L}\p{N}_])#[\p{L}\p{N}_]+/gu) ?? []).length;
}

export function countMentions(text: string): number {
  return (text.match(/(?<![\p{L}\p{N}_])@[\p{L}\p{N}_]+/gu) ?? []).length;
}

export interface NetworkPreview {
  network: SocialNetwork;
  chars: number;
  max: number;
  /** Plain-words problems that would stop this post going out. Empty when it is fine. */
  problems: string[];
  /** Things worth knowing that do not stop the post. */
  notes: string[];
  ok: boolean;
}

/** How a post reads on one network: its length against the limit and what would stop it.
 *  Mirrors the server's rules, which are the ones that count. */
export function previewFor(network: SocialNetwork, text: string, imageUrl: string): NetworkPreview {
  const trimmed = text.trim();
  const image = imageUrl.trim();
  const chars = [...text].length;
  const problems: string[] = [];
  const notes: string[] = [];
  const max = network === "instagram" ? INSTAGRAM_CAPTION_MAX : FACEBOOK_TEXT_MAX;
  if (!trimmed) problems.push("Write some text first.");
  if (chars > max) problems.push(`Too long: at most ${max.toLocaleString("en-AU")} characters.`);
  if (image && !/^https?:\/\/\S+$/i.test(image)) {
    problems.push("The image address must start with https://");
  }
  if (network === "instagram") {
    if (!image) problems.push("Instagram needs a picture. Add an image address.");
    const tags = countHashtags(text);
    if (tags > INSTAGRAM_HASHTAG_MAX) {
      problems.push(`Instagram takes at most ${INSTAGRAM_HASHTAG_MAX} hashtags (this has ${tags}).`);
    }
    const mentions = countMentions(text);
    if (mentions > INSTAGRAM_MENTION_MAX) {
      problems.push(`Instagram takes at most ${INSTAGRAM_MENTION_MAX} @ mentions.`);
    }
    notes.push("Instagram only takes JPEG pictures, and links in a caption are not clickable.");
  } else if (!image) {
    notes.push("A Facebook post can be text alone; a picture makes it stand out.");
  }
  return { network, chars, max, problems, notes, ok: problems.length === 0 };
}

export function whenText(iso: string | null): string {
  if (!iso) return "";
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return "";
  return new Intl.DateTimeFormat("en-AU", {
    day: "numeric",
    month: "short",
    hour: "numeric",
    minute: "2-digit",
    timeZone: "Australia/Brisbane",
  }).format(at);
}

/** What the history says about a post, so a log-only "posted" is never mistaken for a
 *  real one. */
export function outcomeText(post: {
  status: PostStatus;
  poster: "log" | "meta" | null;
  error: string | null;
}): string {
  if (post.status === "draft") return "Not sent yet.";
  if (post.status === "failed") return post.error ?? "The post was not sent.";
  return post.poster === "meta" ? "Published." : "Logged only. Nothing was published.";
}
