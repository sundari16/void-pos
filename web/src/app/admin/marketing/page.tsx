"use client";

import { useCallback, useEffect, useId, useState } from "react";
import { useAdminLocation } from "@/components/admin/AdminProvider";
import {
  Badge,
  Card,
  Dialog,
  ErrorNote,
  inputClass,
  Notice,
  PageHeader,
  primaryButton,
  secondaryButton,
  smallButton,
  Success,
} from "@/components/admin/ui";
import { useMarketingApi } from "@/components/admin/useMarketingApi";
import { errorDetail } from "@/lib/adminApi";
import {
  AUDIENCES,
  audienceText,
  audienceValue,
  confirmText,
  smsParts,
  type AudienceKind,
  type Campaign,
  type CampaignDetail,
  type Channel,
  type MarketingApi,
  type MessageIn,
  type Preview,
} from "@/lib/marketing";

function formatWhen(iso: string | null): string {
  if (!iso) return "";
  return new Date(iso).toLocaleString("en-AU", {
    day: "numeric",
    month: "short",
    year: "numeric",
    hour: "numeric",
    minute: "2-digit",
    timeZone: "Australia/Brisbane",
  });
}

export default function MarketingPage() {
  const { location } = useAdminLocation();
  const api = useMarketingApi();
  if (!api) return null;
  return <Marketing api={api} locationId={location.id} />;
}

function Marketing({ api, locationId }: { api: MarketingApi; locationId: string }) {
  const uid = useId();
  const [channel, setChannel] = useState<Channel>("sms");
  const [subject, setSubject] = useState("");
  const [body, setBody] = useState("");
  const [kind, setKind] = useState<AudienceKind>("all");
  const [valueText, setValueText] = useState("30");
  const [draftId, setDraftId] = useState<string | undefined>();
  const [preview, setPreview] = useState<Preview | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [testTo, setTestTo] = useState("");
  const [testNote, setTestNote] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [history, setHistory] = useState<Campaign[] | null>(null);
  const [showing, setShowing] = useState<CampaignDetail | null>(null);

  const value = audienceValue(kind, valueText);
  const needsValue = kind !== "all";
  const audienceOk = !needsValue || value !== null;
  const message: MessageIn = {
    location_id: locationId,
    channel,
    subject: channel === "email" ? subject : null,
    body,
    audience_kind: kind,
    audience_value: value,
  };
  const ready =
    body.trim().length > 0 && (channel === "sms" || subject.trim().length > 0) && audienceOk;

  const loadHistory = useCallback(() => {
    api
      .campaigns(locationId)
      .then(setHistory)
      .catch((err) => setError(errorDetail(err)));
  }, [api, locationId]);
  useEffect(loadHistory, [loadHistory]);

  // The live count and sample follow what is typed, a moment after the typing stops.
  useEffect(() => {
    if (!audienceOk) return;
    let current = true;
    const timer = setTimeout(() => {
      api
        .preview({
          location_id: locationId,
          channel,
          subject: channel === "email" ? subject : null,
          body,
          audience_kind: kind,
          audience_value: value,
        })
        .then((p) => {
          if (!current) return;
          setPreview(p);
          setPreviewError(null);
        })
        .catch((err) => current && setPreviewError(errorDetail(err)));
    }, 300);
    return () => {
      current = false;
      clearTimeout(timer);
    };
  }, [api, locationId, channel, subject, body, kind, value, audienceOk]);

  async function run<T>(what: () => Promise<T>): Promise<T | undefined> {
    setBusy(true);
    setError(null);
    try {
      return await what();
    } catch (err) {
      setError(errorDetail(err));
      return undefined;
    } finally {
      setBusy(false);
    }
  }

  async function saveDraft() {
    const draft = await run(() => api.saveDraft(message, draftId));
    if (draft) {
      setDraftId(draft.id);
      setSaved("Draft saved.");
      loadHistory();
    }
  }

  async function sendTest() {
    setTestNote(null);
    const out = await run(() =>
      api.sendTest({
        location_id: locationId,
        channel,
        subject: channel === "email" ? subject : null,
        body,
        to: testTo,
      }),
    );
    if (!out) return;
    setTestNote(
      out.status === "sent"
        ? out.sender.real
          ? `Test sent to ${testTo}.`
          : "Test done, but nothing was really sent: this shop is using the log-only sender."
        : `The test didn't send: ${out.detail ?? "the sender refused it"}.`,
    );
  }

  async function send() {
    if (!preview) return;
    const done = await run(async () => {
      const draft = await api.saveDraft(message, draftId);
      setDraftId(draft.id);
      return api.send(draft.id, preview.count);
    });
    setConfirming(false);
    if (done) {
      setShowing(done);
      setDraftId(undefined);
      setBody("");
      setSubject("");
      setSaved(null);
      loadHistory();
    }
  }

  async function open(c: Campaign) {
    if (c.status === "draft") {
      setDraftId(c.id);
      setChannel(c.channel);
      setSubject(c.subject ?? "");
      setBody(c.body);
      setKind(c.audience_kind);
      if (c.audience_value) setValueText(String(c.audience_value));
      setSaved("Draft opened.");
      return;
    }
    const detail = await run(() => api.campaign(c.id));
    if (detail) setShowing(detail);
  }

  const parts = channel === "sms" ? smsParts(body.length) : 0;

  return (
    <div className="space-y-4">
      <PageHeader title="Marketing" />
      <p className="text-sm text-muted">
        Send a text or email to customers who said yes to offers. Every message names your
        business and carries a way to opt out, as Australian spam rules require.
      </p>

      {preview && !preview.sender.real && (
        <Notice>
          {preview.sender.problem
            ? `${preview.sender.problem}. `
            : "This shop is using the log-only sender: messages are written to its log and nothing is really sent. "}
          Connect {channel === "sms" ? "Twilio" : "SendGrid"} to send for real.
        </Notice>
      )}
      {preview && !preview.link_public && (
        <Notice>
          No public web address is set, so the unsubscribe link in each message ({preview.link_base})
          only works on the shop&apos;s own network. Set VOIDPOS_PUBLIC_WEB_URL before sending for
          real.
        </Notice>
      )}

      <Card title="Write a message">
        <div className="space-y-3">
          <div className="flex gap-2" role="group" aria-label="Channel">
            {(["sms", "email"] as const).map((c) => (
              <button
                key={c}
                type="button"
                aria-pressed={channel === c}
                onClick={() => setChannel(c)}
                className={channel === c ? primaryButton : secondaryButton}
              >
                {c === "sms" ? "Text message" : "Email"}
              </button>
            ))}
          </div>
          {channel === "email" && (
            <div>
              <label htmlFor={`${uid}-subject`} className="mb-1 block text-sm font-medium">
                Subject
              </label>
              <input
                id={`${uid}-subject`}
                value={subject}
                maxLength={200}
                onChange={(e) => setSubject(e.target.value)}
                className={inputClass}
              />
            </div>
          )}
          <div>
            <label htmlFor={`${uid}-body`} className="mb-1 block text-sm font-medium">
              Message
            </label>
            <textarea
              id={`${uid}-body`}
              value={body}
              maxLength={1000}
              rows={5}
              onChange={(e) => setBody(e.target.value)}
              placeholder="Hi {name}, this week only: two dosas for the price of one."
              className={inputClass}
            />
            <p className="mt-1 text-xs text-muted">
              {"{name}"} becomes the customer&apos;s first name. Your business name and the opt-out
              {channel === "sms" ? " line" : " link"} are added for you.
              {parts > 0 && ` ${body.length} characters, about ${parts} text part${parts === 1 ? "" : "s"} before the opt-out line.`}
            </p>
          </div>
        </div>
      </Card>

      <Card title="Who gets it">
        <div className="flex flex-wrap items-end gap-3">
          <div>
            <label htmlFor={`${uid}-aud`} className="mb-1 block text-sm font-medium">
              Customers
            </label>
            <select
              id={`${uid}-aud`}
              value={kind}
              onChange={(e) => setKind(e.target.value as AudienceKind)}
              className={inputClass}
            >
              {AUDIENCES.map((a) => (
                <option key={a.kind} value={a.kind}>
                  {a.label}
                </option>
              ))}
            </select>
          </div>
          {needsValue && (
            <div className="flex items-end gap-2">
              <div>
                <label htmlFor={`${uid}-val`} className="sr-only">
                  Number
                </label>
                <input
                  id={`${uid}-val`}
                  inputMode="numeric"
                  value={valueText}
                  onChange={(e) => setValueText(e.target.value)}
                  className={`${inputClass} w-24`}
                />
              </div>
              <span className="pb-2 text-sm text-muted">
                {AUDIENCES.find((a) => a.kind === kind)?.unit}
              </span>
            </div>
          )}
        </div>
        <p className="mt-3 text-sm" aria-live="polite">
          {!audienceOk ? (
            "Enter a whole number, 1 or more."
          ) : previewError ? (
            <span className="text-red-700 dark:text-red-300">{previewError}</span>
          ) : preview ? (
            <>
              <span className="text-lg font-semibold">{preview.count}</span>{" "}
              {preview.count === 1 ? "person" : "people"} with{" "}
              {channel === "sms" ? "a phone number" : "an email address"}, opted in, ({audienceText(kind, value)}).
            </>
          ) : (
            "Counting…"
          )}
        </p>
      </Card>

      {preview?.sample && audienceOk && (
        <Card title="Preview">
          <p className="mb-2 text-xs text-muted">
            What {preview.count > 0 ? "the first person" : "a sample customer"} would get
            {preview.count > 0 ? ` (${preview.sample.to})` : ""}.
          </p>
          {preview.sample.subject && (
            <p className="mb-1 text-sm font-semibold">{preview.sample.subject}</p>
          )}
          <pre className="whitespace-pre-wrap break-words rounded-lg bg-background p-3 font-sans text-sm">
            {preview.sample.body}
          </pre>
        </Card>
      )}

      <Card title="Send a test">
        <div className="flex flex-wrap items-end gap-2">
          <div className="min-w-56 flex-1">
            <label htmlFor={`${uid}-test`} className="mb-1 block text-sm font-medium">
              {channel === "sms" ? "Your mobile number" : "Your email address"}
            </label>
            <input
              id={`${uid}-test`}
              value={testTo}
              onChange={(e) => setTestTo(e.target.value)}
              inputMode={channel === "sms" ? "tel" : "email"}
              className={inputClass}
            />
          </div>
          <button
            type="button"
            disabled={busy || !ready || !testTo.trim()}
            onClick={sendTest}
            className={secondaryButton}
          >
            Send test
          </button>
        </div>
        {testNote && <p className="mt-2 text-sm text-muted">{testNote}</p>}
      </Card>

      {error && <ErrorNote>{error}</ErrorNote>}
      {saved && <Success>{saved}</Success>}

      <div className="flex flex-wrap gap-2">
        <button
          type="button"
          disabled={busy || !ready || !preview || preview.count === 0}
          onClick={() => setConfirming(true)}
          className={primaryButton}
        >
          Send to {preview ? preview.count : "…"} {preview?.count === 1 ? "person" : "people"}
        </button>
        <button type="button" disabled={busy || !ready} onClick={saveDraft} className={secondaryButton}>
          Save draft
        </button>
      </div>

      <History history={history} onOpen={open} />

      {confirming && preview && (
        <Dialog title="Send this campaign?" onClose={() => setConfirming(false)}>
          <p className="text-sm">{confirmText(preview.count, channel, preview.sender)}</p>
          <p className="mt-2 text-sm text-muted">Audience: {audienceText(kind, value)}.</p>
          {!preview.link_public && (
            <p className="mt-2 text-sm text-amber-800 dark:text-amber-200">
              The unsubscribe link only works on the shop&apos;s own network.
            </p>
          )}
          <div className="mt-4 flex gap-2">
            <button type="button" disabled={busy} onClick={send} className={primaryButton}>
              {busy ? "Sending…" : preview.sender.real ? "Send now" : "Go ahead (nothing is really sent)"}
            </button>
            <button type="button" onClick={() => setConfirming(false)} className={secondaryButton}>
              Cancel
            </button>
          </div>
        </Dialog>
      )}

      {showing && <Results campaign={showing} onClose={() => setShowing(null)} />}
    </div>
  );
}

function History({
  history,
  onOpen,
}: {
  history: Campaign[] | null;
  onOpen: (c: Campaign) => void;
}) {
  return (
    <section className="space-y-2">
      <h2 className="text-lg font-semibold">Past campaigns</h2>
      {!history && <p className="text-sm text-muted">Loading…</p>}
      {history?.length === 0 && <p className="text-sm text-muted">Nothing sent yet.</p>}
      {history && history.length > 0 && (
        <div className="overflow-x-auto rounded-2xl border border-border bg-surface">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-border text-xs uppercase tracking-wide text-muted">
              <tr>
                <th className="px-4 py-2.5 font-semibold">When</th>
                <th className="px-4 py-2.5 font-semibold">Message</th>
                <th className="px-4 py-2.5 font-semibold">Audience</th>
                <th className="px-4 py-2.5 text-right font-semibold">Sent</th>
                <th className="px-4 py-2.5" />
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {history.map((c) => (
                <tr key={c.id}>
                  <td className="px-4 py-2.5 whitespace-nowrap">
                    {formatWhen(c.sent_at ?? c.created_at)}
                  </td>
                  <td className="max-w-xs px-4 py-2.5">
                    <Badge tone="neutral">{c.channel === "sms" ? "Text" : "Email"}</Badge>{" "}
                    <span className="break-words">{c.subject || c.body.slice(0, 60)}</span>
                  </td>
                  <td className="px-4 py-2.5 text-muted">
                    {audienceText(c.audience_kind, c.audience_value)}
                  </td>
                  <td className="px-4 py-2.5 text-right tabular-nums">
                    {c.status === "draft" ? (
                      <Badge tone="warn">Draft</Badge>
                    ) : (
                      <>
                        {c.sent_count}/{c.recipients_count}
                        {c.sender === "log" && (
                          <>
                            {" "}
                            <Badge tone="warn">Not really sent</Badge>
                          </>
                        )}
                      </>
                    )}
                  </td>
                  <td className="px-4 py-2.5 text-right">
                    <button onClick={() => onOpen(c)} className={smallButton}>
                      {c.status === "draft" ? "Edit" : "Results"}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

function Results({ campaign, onClose }: { campaign: CampaignDetail; onClose: () => void }) {
  return (
    <Dialog title="Campaign results" onClose={onClose} wide>
      <p className="text-sm">
        {campaign.sent_count} sent, {campaign.failed_count} failed
        {campaign.skipped_count > 0 && `, ${campaign.skipped_count} skipped`} of{" "}
        {campaign.recipients_count}. Sent {formatWhen(campaign.sent_at)} by {campaign.created_by}.
      </p>
      {campaign.sender === "log" && (
        <p className="mt-2 text-sm text-amber-800 dark:text-amber-200">
          Nothing was really sent: this campaign went through the log-only sender.
        </p>
      )}
      <ul className="mt-3 divide-y divide-border text-sm">
        {campaign.deliveries.map((d) => (
          <li key={d.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
            <span>
              <span className="font-medium">{d.customer_name || "No name"}</span>{" "}
              <span className="text-muted">{d.address}</span>
            </span>
            <span className="flex items-center gap-2">
              {d.detail && <span className="text-xs text-muted">{d.detail}</span>}
              <Badge tone={d.status === "sent" ? "good" : d.status === "failed" ? "bad" : "neutral"}>
                {d.status}
              </Badge>
            </span>
          </li>
        ))}
      </ul>
    </Dialog>
  );
}
