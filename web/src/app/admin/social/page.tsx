"use client";

import { useCallback, useEffect, useId, useMemo, useState } from "react";
import { useAdmin, useAdminLocation } from "@/components/admin/AdminProvider";
import {
  Badge,
  Card,
  ConfirmButton,
  ErrorNote,
  Field,
  inputClass,
  Notice,
  PageHeader,
  primaryButton,
  secondaryButton,
  smallButton,
  Success,
} from "@/components/admin/ui";
import { errorDetail } from "@/lib/adminApi";
import type { TillMenuItem } from "@/lib/types";
import {
  NETWORK_NAMES,
  outcomeText,
  previewFor,
  STATUS_LABELS,
  storefrontLink,
  THEMES,
  TONES,
  whenText,
} from "@/lib/social";
import {
  createSocialApi,
  type CaptionOption,
  type SocialNetwork,
  type SocialPostOut,
  type SocialStatus,
  type SocialTheme,
  type SocialTone,
} from "@/lib/socialApi";

const NETWORKS: SocialNetwork[] = ["facebook", "instagram"];
const STATUS_TONE = { draft: "neutral", posted: "good", failed: "bad" } as const;

export default function SocialPage() {
  const { token } = useAdmin();
  const { api: adminApi, location } = useAdminLocation();
  const social = useMemo(
    () => createSocialApi(token ?? "", location.id),
    [token, location.id],
  );

  const [status, setStatus] = useState<SocialStatus | null>(null);
  const [dishes, setDishes] = useState<TillMenuItem[]>([]);
  const [posts, setPosts] = useState<SocialPostOut[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  // The brief
  const [theme, setTheme] = useState<SocialTheme>("todays_special");
  const [tone, setTone] = useState<SocialTone>("friendly");
  const [dishId, setDishId] = useState("");
  const [details, setDetails] = useState("");
  const [seed, setSeed] = useState(0);
  const [options, setOptions] = useState<CaptionOption[]>([]);
  const [suggesting, setSuggesting] = useState(false);

  // The post being written
  const [text, setText] = useState("");
  const [imageUrl, setImageUrl] = useState("");
  const [link, setLink] = useState("");
  const [picked, setPicked] = useState<Record<SocialNetwork, boolean>>({
    facebook: true,
    instagram: false,
  });
  const [editing, setEditing] = useState<SocialPostOut | null>(null);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState<string | null>(null);
  const uid = useId();

  const loadPosts = useCallback(async () => {
    try {
      setPosts(await social.posts());
    } catch (err) {
      setError(errorDetail(err));
    }
  }, [social]);

  useEffect(() => {
    social.status().then(setStatus, (err) => setError(errorDetail(err)));
    adminApi.menu(location.id).then(
      (menu) => setDishes(menu.items.filter((item) => item.is_available)),
      () => setDishes([]),
    );
    loadPosts();
  }, [social, adminApi, location.id, loadPosts]);

  const needs = THEMES.find((t) => t.value === theme)?.needs ?? "none";
  const storefront =
    typeof window === "undefined" ? "" : storefrontLink(window.location.origin, location.id);
  const chosen = NETWORKS.filter((n) => picked[n]);
  const previews = NETWORKS.map((n) => previewFor(n, text, imageUrl));

  async function suggest(nextSeed: number) {
    setError(null);
    setDone(null);
    setSuggesting(true);
    try {
      setOptions(
        await social.captions({
          theme,
          tone,
          dish_id: dishId || null,
          details: details.trim() || null,
          link: theme === "order_online" ? storefront : null,
          count: 3,
          seed: nextSeed,
        }),
      );
      setSeed(nextSeed);
    } catch (err) {
      setError(errorDetail(err));
    } finally {
      setSuggesting(false);
    }
  }

  function useOption(option: CaptionOption) {
    setText(option.text);
    if (theme === "order_online") setLink(storefront);
    setEditing(null);
    setDone(null);
  }

  function loadForEdit(post: SocialPostOut) {
    setEditing(post);
    setText(post.text);
    setImageUrl(post.image_url ?? "");
    setLink(post.link ?? "");
    setPicked({ facebook: post.network === "facebook", instagram: post.network === "instagram" });
    setError(null);
    setDone(null);
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  function clearEditor() {
    setEditing(null);
    setText("");
    setImageUrl("");
    setLink("");
    setOptions([]);
  }

  /** Save one draft per chosen network (or update the one being edited), and send them
   *  now when asked. A network that refuses leaves its own failed post with the reason. */
  async function save(sendNow: boolean) {
    setError(null);
    setDone(null);
    if (chosen.length === 0) {
      setError("Pick Facebook, Instagram or both.");
      return;
    }
    const problems = chosen.flatMap((n) => {
      const p = previews.find((x) => x.network === n);
      return p && !p.ok ? p.problems.map((m) => `${NETWORK_NAMES[n]}: ${m}`) : [];
    });
    if (problems.length > 0) {
      setError(problems.join(" "));
      return;
    }
    setBusy(true);
    const notes: string[] = [];
    try {
      for (const network of chosen) {
        const body = {
          network,
          text,
          image_url: imageUrl.trim() || null,
          link: link.trim() || null,
        };
        let post =
          editing && editing.network === network
            ? await social.editDraft(editing.id, body)
            : await social.saveDraft(body);
        if (sendNow) {
          post = await social.postNow(post.id);
          notes.push(
            post.status === "posted"
              ? `${NETWORK_NAMES[network]}: ${outcomeText(post)}`
              : `${NETWORK_NAMES[network]} failed: ${post.error ?? "not sent"}`,
          );
        } else {
          notes.push(`${NETWORK_NAMES[network]}: saved as a draft.`);
        }
      }
      setDone(notes.join(" "));
      if (!notes.some((n) => n.includes("failed"))) clearEditor();
      else setEditing(null);
    } catch (err) {
      setError(errorDetail(err));
    } finally {
      setBusy(false);
      await loadPosts();
    }
  }

  async function sendPost(post: SocialPostOut) {
    setError(null);
    setDone(null);
    try {
      const out = await social.postNow(post.id);
      setDone(
        out.status === "posted"
          ? `${NETWORK_NAMES[out.network]}: ${outcomeText(out)}`
          : `${NETWORK_NAMES[out.network]} failed: ${out.error ?? "not sent"}`,
      );
    } catch (err) {
      setError(errorDetail(err));
    }
    await loadPosts();
  }

  async function removePost(post: SocialPostOut) {
    try {
      await social.deleteDraft(post.id);
      if (editing?.id === post.id) clearEditor();
    } catch (err) {
      setError(errorDetail(err));
    }
    await loadPosts();
  }

  return (
    <div className="space-y-4">
      <PageHeader title="Social" />

      {status && !status.real && (
        <Notice>
          <strong>Nothing is really published.</strong> Posting is set to log only, so a post
          you send is written to the server's log and goes nowhere. To post to Facebook and
          Instagram for real, set up the Meta connection (see docs/social.md).
        </Notice>
      )}
      {status?.real && (
        <p className="text-sm text-muted">
          Posting for real through Meta.{" "}
          {status.facebook_ready ? "Facebook is set up." : "Facebook is not set up."}{" "}
          {status.instagram_ready ? "Instagram is set up." : "Instagram is not set up."}
        </p>
      )}
      {error && <ErrorNote>{error}</ErrorNote>}
      {done && <Success>{done}</Success>}

      <Card title="1. What is the post about?">
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="About" htmlFor={`${uid}-theme`}>
            <select
              id={`${uid}-theme`}
              className={inputClass}
              value={theme}
              onChange={(e) => setTheme(e.target.value as SocialTheme)}
            >
              {THEMES.map((t) => (
                <option key={t.value} value={t.value}>
                  {t.label}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Tone" htmlFor={`${uid}-tone`}>
            <select
              id={`${uid}-tone`}
              className={inputClass}
              value={tone}
              onChange={(e) => setTone(e.target.value as SocialTone)}
            >
              {TONES.map((t) => (
                <option key={t.value} value={t.value}>
                  {t.label}
                </option>
              ))}
            </select>
          </Field>
          {(needs === "dish" || theme === "weekend_offer" || theme === "order_online") && (
            <Field
              label={needs === "dish" ? "Dish" : "Mention a dish (optional)"}
              htmlFor={`${uid}-dish`}
              hint="The name and price come from your menu."
            >
              <select
                id={`${uid}-dish`}
                className={inputClass}
                value={dishId}
                onChange={(e) => setDishId(e.target.value)}
              >
                <option value="">{needs === "dish" ? "Pick a dish…" : "No dish"}</option>
                {dishes.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.name}
                  </option>
                ))}
              </select>
            </Field>
          )}
          {needs === "details" && (
            <Field
              label={theme === "weekend_offer" ? "The offer" : "Days and hours"}
              htmlFor={`${uid}-details`}
              hint={
                theme === "weekend_offer"
                  ? "For example: two curries for $30, Friday to Sunday"
                  : "For example: Open 5 to 9pm on Christmas Eve, closed Christmas Day"
              }
              className="sm:col-span-2"
            >
              <input
                id={`${uid}-details`}
                className={inputClass}
                value={details}
                maxLength={500}
                onChange={(e) => setDetails(e.target.value)}
              />
            </Field>
          )}
        </div>
        <div className="mt-3 flex flex-wrap gap-2">
          <button
            type="button"
            className={primaryButton}
            disabled={suggesting}
            onClick={() => suggest(0)}
          >
            {suggesting ? "Writing…" : "Suggest wording"}
          </button>
          {options.length > 0 && (
            <button
              type="button"
              className={secondaryButton}
              disabled={suggesting}
              onClick={() => suggest(seed + 1)}
            >
              More ideas
            </button>
          )}
        </div>
        {options.length > 0 && (
          <ul className="mt-3 space-y-2">
            {options.map((option, i) => (
              <li key={`${seed}-${i}`} className="rounded-lg border border-border p-3">
                <p className="whitespace-pre-wrap text-sm">{option.text}</p>
                <button type="button" className={`${smallButton} mt-2`} onClick={() => useOption(option)}>
                  Use this one
                </button>
              </li>
            ))}
          </ul>
        )}
      </Card>

      <Card title={editing ? "2. Edit your post" : "2. Your post"}>
        <div className="space-y-3">
          <Field label="Text" htmlFor={`${uid}-text`} hint="Change anything you like.">
            <textarea
              id={`${uid}-text`}
              className={`${inputClass} min-h-40`}
              value={text}
              onChange={(e) => setText(e.target.value)}
            />
          </Field>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field
              label="Picture address"
              htmlFor={`${uid}-image`}
              hint="The web address of a JPEG photo. Instagram needs one."
            >
              <input
                id={`${uid}-image`}
                className={inputClass}
                inputMode="url"
                placeholder="https://"
                value={imageUrl}
                onChange={(e) => setImageUrl(e.target.value)}
              />
            </Field>
            <Field
              label="Link (optional)"
              htmlFor={`${uid}-link`}
              hint={`Your online ordering page is ${storefront || "/order/…"}`}
            >
              <input
                id={`${uid}-link`}
                className={inputClass}
                inputMode="url"
                placeholder="https://"
                value={link}
                onChange={(e) => setLink(e.target.value)}
              />
            </Field>
          </div>

          <fieldset>
            <legend className="mb-1 text-sm font-medium">Post to</legend>
            <div className="flex flex-wrap gap-4">
              {NETWORKS.map((n) => (
                <label key={n} className="flex items-center gap-2">
                  <input
                    type="checkbox"
                    checked={picked[n]}
                    disabled={editing !== null}
                    onChange={(e) => setPicked({ ...picked, [n]: e.target.checked })}
                  />
                  {NETWORK_NAMES[n]}
                </label>
              ))}
            </div>
          </fieldset>

          <div className="grid gap-3 sm:grid-cols-2" aria-label="How it will read">
            {previews.map((p) => (
              <div
                key={p.network}
                className={`rounded-lg border p-3 text-sm ${picked[p.network] ? "border-border" : "border-border opacity-50"}`}
              >
                <p className="font-medium">
                  {NETWORK_NAMES[p.network]}{" "}
                  <span className="font-normal text-muted">
                    {p.chars.toLocaleString("en-AU")} of {p.max.toLocaleString("en-AU")} characters
                  </span>
                </p>
                {p.problems.map((m) => (
                  <p key={m} className="mt-1 text-red-700 dark:text-red-300">
                    {m}
                  </p>
                ))}
                {p.ok && text.trim() && <p className="mt-1 text-emerald-700 dark:text-emerald-300">Ready to post.</p>}
                {p.notes.map((m) => (
                  <p key={m} className="mt-1 text-xs text-muted">
                    {m}
                  </p>
                ))}
              </div>
            ))}
          </div>

          <div className="flex flex-wrap gap-2">
            <button type="button" className={primaryButton} disabled={busy} onClick={() => save(true)}>
              {busy ? "Working…" : status && !status.real ? "Post (log only)" : "Post now"}
            </button>
            <button type="button" className={secondaryButton} disabled={busy} onClick={() => save(false)}>
              Save as draft
            </button>
            {(text || editing) && (
              <button type="button" className={smallButton} disabled={busy} onClick={clearEditor}>
                Start again
              </button>
            )}
          </div>
        </div>
      </Card>

      <Card title="History">
        {!posts && <p className="text-sm text-muted">Loading…</p>}
        {posts && posts.length === 0 && <p className="text-muted">No posts yet.</p>}
        {posts && posts.length > 0 && (
          <ul className="divide-y divide-border">
            {posts.map((post) => (
              <li key={post.id} className="space-y-1 py-3">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-medium">{NETWORK_NAMES[post.network]}</span>
                  <Badge tone={STATUS_TONE[post.status]}>{STATUS_LABELS[post.status]}</Badge>
                  <span className="text-xs text-muted">
                    {whenText(post.posted_at ?? post.created_at)}
                  </span>
                </div>
                <p className="line-clamp-3 whitespace-pre-wrap text-sm">{post.text}</p>
                <p
                  className={`text-sm ${post.status === "failed" ? "text-red-700 dark:text-red-300" : "text-muted"}`}
                >
                  {outcomeText(post)}
                </p>
                {post.status !== "posted" && (
                  <div className="flex flex-wrap gap-2 pt-1">
                    <button type="button" className={smallButton} onClick={() => loadForEdit(post)}>
                      Edit
                    </button>
                    <button type="button" className={smallButton} onClick={() => sendPost(post)}>
                      {post.status === "failed" ? "Try again" : "Post now"}
                    </button>
                    <ConfirmButton
                      label="Delete"
                      question="Delete this post?"
                      confirmLabel="Delete"
                      onConfirm={() => removePost(post)}
                    />
                  </div>
                )}
              </li>
            ))}
          </ul>
        )}
      </Card>
    </div>
  );
}
