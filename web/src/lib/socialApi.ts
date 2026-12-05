// Typed client for the back-office social posts (/admin/locations/{id}/social/...).
// Same patterns as adminApi.ts: the venue admin token on every call, errors as ApiError.

import { ApiError } from "./api";
import { apiBase } from "./config";

type Fetch = (input: string, init?: RequestInit) => Promise<Response>;

export type SocialNetwork = "facebook" | "instagram";
export type SocialTheme =
  | "dish"
  | "new_dish"
  | "todays_special"
  | "weekend_offer"
  | "holiday_hours"
  | "order_online";
export type SocialTone = "friendly" | "punchy" | "festive";
export type PostStatus = "draft" | "posted" | "failed";

export interface SocialStatus {
  poster: "log" | "meta";
  /** false: the log-only poster is active and nothing is really published. */
  real: boolean;
  facebook_ready: boolean;
  instagram_ready: boolean;
  graph_version: string | null;
}

export interface CaptionRequest {
  theme: SocialTheme;
  tone: SocialTone;
  dish_id?: string | null;
  details?: string | null;
  suburb?: string | null;
  link?: string | null;
  count?: number;
  seed?: number;
}

export interface CaptionOption {
  text: string;
  hashtags: string[];
}

export interface PostIn {
  network: SocialNetwork;
  text: string;
  image_url?: string | null;
  link?: string | null;
}

export interface SocialPostOut {
  id: string;
  location_id: string;
  network: SocialNetwork;
  text: string;
  image_url: string | null;
  link: string | null;
  status: PostStatus;
  /** Which backend handled the last attempt: "log" means nothing was published. */
  poster: "log" | "meta" | null;
  external_ref: string | null;
  error: string | null;
  created_by: string;
  posted_by: string | null;
  posted_at: string | null;
  created_at: string;
}

async function toApiError(res: Response): Promise<ApiError> {
  try {
    const body = (await res.json()) as Record<string, unknown>;
    const detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body);
    const code = typeof body.code === "string" ? body.code : `http_${res.status}`;
    return new ApiError(res.status, code, detail, body);
  } catch {
    return new ApiError(res.status, `http_${res.status}`, res.statusText || "request failed");
  }
}

const enc = encodeURIComponent;

export function createSocialApi(
  token: string,
  locationId: string,
  fetchImpl: Fetch = (input, init) => fetch(input, init),
  base = () => apiBase(),
) {
  const root = `/admin/locations/${enc(locationId)}/social`;

  async function request<T>(
    path: string,
    method: "GET" | "POST" | "PUT" | "DELETE" = "GET",
    body?: unknown,
  ): Promise<T> {
    const headers: Record<string, string> = { Authorization: `Bearer ${token}` };
    if (body !== undefined) headers["Content-Type"] = "application/json";
    let res: Response;
    try {
      res = await fetchImpl(`${base()}${root}${path}`, {
        method,
        headers,
        body: body === undefined ? undefined : JSON.stringify(body),
      });
    } catch {
      throw new ApiError(0, "network_error", `can't reach the server at ${base()}`);
    }
    if (!res.ok) throw await toApiError(res);
    if (res.status === 204) return undefined as T;
    return (await res.json()) as T;
  }

  return {
    status(): Promise<SocialStatus> {
      return request("/status");
    },
    captions(body: CaptionRequest): Promise<CaptionOption[]> {
      return request("/captions", "POST", body);
    },
    posts(status?: PostStatus): Promise<SocialPostOut[]> {
      return request(status ? `/posts?status=${enc(status)}` : "/posts");
    },
    saveDraft(body: PostIn): Promise<SocialPostOut> {
      return request("/posts", "POST", body);
    },
    editDraft(postId: string, body: PostIn): Promise<SocialPostOut> {
      return request(`/posts/${enc(postId)}`, "PUT", body);
    },
    postNow(postId: string): Promise<SocialPostOut> {
      return request(`/posts/${enc(postId)}/post`, "POST");
    },
    deleteDraft(postId: string): Promise<void> {
      return request(`/posts/${enc(postId)}`, "DELETE");
    },
  };
}

export type SocialApi = ReturnType<typeof createSocialApi>;
