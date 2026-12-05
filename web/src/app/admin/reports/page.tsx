"use client";

import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import { useAdmin, useAdminLocation } from "@/components/admin/AdminProvider";
import { Card, ErrorNote, PageHeader, smallButton } from "@/components/admin/ui";
import { errorDetail } from "@/lib/adminApi";
import { formatClock, todayIn } from "@/lib/adminSession";
import { formatCents } from "@/lib/money";
import {
  PRESETS,
  REPORT_TABS,
  barPercent,
  createReportsApi,
  describeRange,
  formatHours,
  formatShare,
  hourLabel,
  presetRange,
  reportFileName,
  type HoursRow,
  type RangePreset,
  type ReportId,
  type ReportMap,
} from "@/lib/reports";

export default function ReportsPage() {
  const { token } = useAdmin();
  const { location } = useAdminLocation();
  const api = useMemo(() => createReportsApi(token ?? ""), [token]);
  const today = todayIn(location.timezone);
  const [preset, setPreset] = useState<RangePreset>("this_week");
  const [custom, setCustom] = useState({ start: today, end: today });
  const [tab, setTab] = useState<ReportId>("by-day");
  const [data, setData] = useState<ReportMap[ReportId] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [downloading, setDownloading] = useState(false);

  const span = presetRange(preset, today, custom);
  const { start, end } = span;
  const badCustom = preset === "custom" && (!start || !end || end < start);

  const load = useCallback(async () => {
    if (!start || !end || end < start) return;
    setLoading(true);
    setError(null);
    try {
      setData(await api.report(location.id, tab, { start, end }));
    } catch (err) {
      setData(null);
      setError(errorDetail(err));
    } finally {
      setLoading(false);
    }
  }, [api, location.id, tab, start, end]);

  useEffect(() => {
    load();
  }, [load]);

  async function download() {
    setDownloading(true);
    setError(null);
    try {
      const blob = await api.csv(location.id, tab, { start, end });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = reportFileName(tab, { start, end });
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (err) {
      setError(`Download failed: ${errorDetail(err)}`);
    } finally {
      setDownloading(false);
    }
  }

  return (
    <div className="space-y-4">
      <PageHeader title="Reports">
        <button onClick={load} className={smallButton}>
          Refresh
        </button>
        <button onClick={download} disabled={downloading || badCustom} className={smallButton}>
          {downloading ? "Preparing…" : "Download CSV"}
        </button>
      </PageHeader>

      <div className="flex flex-wrap items-center gap-1" role="group" aria-label="Date range">
        {PRESETS.map((p) => (
          <button
            key={p.id}
            onClick={() => setPreset(p.id)}
            aria-pressed={preset === p.id}
            className={`rounded-lg px-3 py-1.5 text-sm font-medium ${
              preset === p.id ? "bg-accent text-white" : "text-muted hover:bg-surface"
            }`}
          >
            {p.label}
          </button>
        ))}
        {preset === "custom" && (
          <span className="ml-2 flex flex-wrap items-center gap-2 text-sm">
            <label htmlFor="range-start" className="sr-only">
              From
            </label>
            <input
              id="range-start"
              type="date"
              value={custom.start}
              onChange={(e) => setCustom({ ...custom, start: e.target.value })}
              className="rounded-lg border border-border bg-surface px-2 py-1.5"
            />
            <span className="text-muted">to</span>
            <label htmlFor="range-end" className="sr-only">
              To
            </label>
            <input
              id="range-end"
              type="date"
              value={custom.end}
              onChange={(e) => setCustom({ ...custom, end: e.target.value })}
              className="rounded-lg border border-border bg-surface px-2 py-1.5"
            />
          </span>
        )}
      </div>
      <p className="text-sm text-muted">
        {badCustom ? "Pick a start date and an end date after it." : describeRange(span)}
      </p>

      <div className="flex flex-wrap gap-1 border-b border-border" role="tablist">
        {REPORT_TABS.map((t) => (
          <button
            key={t.id}
            role="tab"
            aria-selected={tab === t.id}
            onClick={() => {
              setData(null);
              setTab(t.id);
            }}
            className={`-mb-px rounded-t-lg border-b-2 px-3 py-2 text-sm font-medium ${
              tab === t.id
                ? "border-accent text-foreground"
                : "border-transparent text-muted hover:text-foreground"
            }`}
          >
            {t.label}
          </button>
        ))}
      </div>

      {error && <ErrorNote>{error}</ErrorNote>}
      {loading && !data && <p className="text-sm text-muted">Loading…</p>}
      {data && <ReportView id={tab} data={data} timezone={location.timezone} />}
    </div>
  );
}

function ReportView({ id, data, timezone }: { id: ReportId; data: ReportMap[ReportId]; timezone: string }) {
  switch (id) {
    case "by-day":
      return <ByDay data={data as ReportMap["by-day"]} />;
    case "by-hour":
      return <ByHour data={data as ReportMap["by-hour"]} />;
    case "by-item":
      return <ByItem data={data as ReportMap["by-item"]} />;
    case "by-category":
      return <ByCategory data={data as ReportMap["by-category"]} />;
    case "by-channel":
      return <ByChannel data={data as ReportMap["by-channel"]} />;
    case "by-payment":
      return <ByPayment data={data as ReportMap["by-payment"]} />;
    case "by-staff":
      return <ByStaff data={data as ReportMap["by-staff"]} />;
    case "by-shift":
      return <ByShift data={data as ReportMap["by-shift"]} timezone={timezone} />;
  }
}

// --- shared bits ----------------------------------------------------------------------

function Bars({ rows }: { rows: { key: string; label: string; value: number; note?: string }[] }) {
  const max = Math.max(0, ...rows.map((r) => r.value));
  return (
    <ul className="space-y-1" aria-label="Chart">
      {rows.map((r) => (
        <li key={r.key} className="flex items-center gap-2 text-sm">
          <span className="w-16 shrink-0 text-muted">{r.label}</span>
          <span className="h-5 min-w-0 flex-1 rounded bg-background">
            <span
              className="block h-5 rounded bg-accent"
              style={{ width: `${barPercent(r.value, max)}%` }}
            />
          </span>
          <span className="w-44 shrink-0 text-right tabular-nums">
            {formatCents(r.value)}
            {r.note && <span className="text-muted"> · {r.note}</span>}
          </span>
        </li>
      ))}
    </ul>
  );
}

function Table({ head, children }: { head: (string | [string, boolean])[]; children: ReactNode }) {
  return (
    <div className="overflow-x-auto rounded-2xl border border-border bg-surface">
      <table className="w-full text-sm">
        <thead className="text-left text-xs uppercase tracking-wide text-muted">
          <tr>
            {head.map((h) => {
              const [label, right] = typeof h === "string" ? [h, false] : h;
              return (
                <th key={label} className={`px-3 py-2 font-medium ${right ? "text-right" : ""}`}>
                  {label}
                </th>
              );
            })}
          </tr>
        </thead>
        <tbody className="divide-y divide-border">{children}</tbody>
      </table>
    </div>
  );
}

const num = "px-3 py-2 text-right tabular-nums";
const total = "bg-background font-semibold";

function Empty({ show, children }: { show: boolean; children: ReactNode }) {
  return show ? <p className="text-sm text-muted">{children}</p> : null;
}

function NotRecorded({ notes }: { notes: string[] }) {
  return (
    <div className="rounded-lg border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900 dark:border-amber-900 dark:bg-amber-950/40 dark:text-amber-200">
      <p className="font-medium">What these figures can&rsquo;t tell you</p>
      <ul className="mt-1 list-disc space-y-1 pl-5">
        {notes.map((n) => (
          <li key={n}>{n}</li>
        ))}
      </ul>
    </div>
  );
}

// --- the reports ----------------------------------------------------------------------

function ByDay({ data }: { data: ReportMap["by-day"] }) {
  const t = data.totals;
  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-4">
        <Stat label="Paid sales" value={formatCents(t.sales_cents)} note={`${t.orders} paid orders`} />
        <Stat label="GST" value={formatCents(t.gst_cents)} note={`ex GST ${formatCents(t.sales_ex_gst_cents)}`} />
        <Stat label="Tips" value={formatCents(t.tips_cents)} note="Not part of sales" />
        <Stat label="Refunds" value={formatCents(t.refunds_cents)} note={`Net sales ${formatCents(t.net_sales_cents)}`} />
      </div>
      <Card title="Sales each day">
        <Bars
          rows={data.rows.map((r) => ({
            key: r.business_date,
            label: `${r.weekday} ${r.business_date.slice(8)}`,
            value: r.sales_cents,
            note: `${r.orders} orders`,
          }))}
        />
      </Card>
      <Table
        head={["Date", ["Orders", true], ["Sales", true], ["GST", true], ["Discounts", true], ["Tips", true], ["Refunds", true], ["Net sales", true]]}
      >
        {data.rows.map((r) => (
          <tr key={r.business_date}>
            <td className="px-3 py-2">
              {r.weekday} {r.business_date}
            </td>
            <td className={num}>{r.orders}</td>
            <td className={num}>{formatCents(r.sales_cents)}</td>
            <td className={num}>{formatCents(r.gst_cents)}</td>
            <td className={num}>{formatCents(r.discounts_cents)}</td>
            <td className={num}>{formatCents(r.tips_cents)}</td>
            <td className={num}>{formatCents(r.refunds_cents)}</td>
            <td className={num}>{formatCents(r.net_sales_cents)}</td>
          </tr>
        ))}
        <tr className={total}>
          <td className="px-3 py-2">Total</td>
          <td className={num}>{t.orders}</td>
          <td className={num}>{formatCents(t.sales_cents)}</td>
          <td className={num}>{formatCents(t.gst_cents)}</td>
          <td className={num}>{formatCents(t.discounts_cents)}</td>
          <td className={num}>{formatCents(t.tips_cents)}</td>
          <td className={num}>{formatCents(t.refunds_cents)}</td>
          <td className={num}>{formatCents(t.net_sales_cents)}</td>
        </tr>
      </Table>
    </div>
  );
}

function ByHour({ data }: { data: ReportMap["by-hour"] }) {
  const busy = data.rows.filter((r) => r.orders > 0);
  const first = busy.length ? busy[0].hour : 0;
  const last = busy.length ? busy[busy.length - 1].hour : 23;
  const shown = data.rows.filter((r) => r.hour >= first && r.hour <= last);
  return (
    <div className="space-y-4">
      <Card title={`Sales by the hour the order was rung up (${data.days} ${data.days === 1 ? "day" : "days"} added together)`}>
        <Empty show={busy.length === 0}>No paid sales in this range.</Empty>
        {busy.length > 0 && (
          <Bars
            rows={shown.map((r) => ({
              key: String(r.hour),
              label: hourLabel(r.hour),
              value: r.sales_cents,
              note: `${r.orders} orders`,
            }))}
          />
        )}
      </Card>
      <p className="text-xs text-muted">Hours are the venue&rsquo;s own clock ({data.timezone}).</p>
    </div>
  );
}

function ByItem({ data }: { data: ReportMap["by-item"] }) {
  return (
    <div className="space-y-3">
      <Empty show={data.rows.length === 0}>No paid sales in this range.</Empty>
      {data.rows.length > 0 && (
        <Table head={["Item", "Category", ["Qty", true], ["Sales", true], ["Share", true]]}>
          {data.rows.map((r) => (
            <tr key={`${r.name}|${r.category ?? ""}`}>
              <td className="px-3 py-2">{r.name}</td>
              <td className="px-3 py-2 text-muted">{r.category ?? "No category"}</td>
              <td className={num}>{r.quantity}</td>
              <td className={num}>{formatCents(r.sales_cents)}</td>
              <td className={num}>{formatShare(r.share_bp)}</td>
            </tr>
          ))}
        </Table>
      )}
      <MixNote totals={data.totals} />
    </div>
  );
}

function MixNote({ totals }: { totals: ReportMap["by-item"]["totals"] }) {
  return (
    <p className="text-xs text-muted">
      Items at the price sold, with extras: {formatCents(totals.sales_cents)}. Discounts{" "}
      {formatCents(totals.discounts_cents)}, surcharges {formatCents(totals.surcharges_cents)}: paid
      sales {formatCents(totals.paid_sales_cents)}.
    </p>
  );
}

function ByCategory({ data }: { data: ReportMap["by-category"] }) {
  return (
    <div className="space-y-3">
      <Empty show={data.rows.length === 0}>No paid sales in this range.</Empty>
      {data.rows.length > 0 && (
        <Table head={["Category", ["Qty", true], ["Sales", true], ["Share", true]]}>
          {data.rows.map((r) => (
            <tr key={r.category ?? ""}>
              <td className="px-3 py-2">{r.category ?? "No category"}</td>
              <td className={num}>{r.quantity}</td>
              <td className={num}>{formatCents(r.sales_cents)}</td>
              <td className={num}>{formatShare(r.share_bp)}</td>
            </tr>
          ))}
        </Table>
      )}
      <MixNote totals={data.totals} />
    </div>
  );
}

function ByChannel({ data }: { data: ReportMap["by-channel"] }) {
  const t = data.totals;
  return (
    <Table head={["Channel", ["Orders", true], ["Sales", true], ["Share", true], ["Average order", true]]}>
      {data.rows.map((r) => (
        <tr key={r.channel}>
          <td className="px-3 py-2">{r.label}</td>
          <td className={num}>{r.orders}</td>
          <td className={num}>{formatCents(r.sales_cents)}</td>
          <td className={num}>{formatShare(r.share_bp)}</td>
          <td className={num}>{formatCents(r.average_cents)}</td>
        </tr>
      ))}
      <tr className={total}>
        <td className="px-3 py-2">Total</td>
        <td className={num}>{t.orders}</td>
        <td className={num}>{formatCents(t.sales_cents)}</td>
        <td className={num} />
        <td className={num}>{formatCents(t.average_cents)}</td>
      </tr>
    </Table>
  );
}

function ByPayment({ data }: { data: ReportMap["by-payment"] }) {
  const t = data.totals;
  return (
    <div className="space-y-3">
      <Empty show={data.rows.length === 0}>No payments in this range.</Empty>
      {data.rows.length > 0 && (
        <Table head={["Paid by", ["Payments", true], ["Paid toward orders", true], ["Tips", true], ["Refunded", true], ["Net", true]]}>
          {data.rows.map((r) => (
            <tr key={r.provider}>
              <td className="px-3 py-2">{r.label}</td>
              <td className={num}>{r.payments}</td>
              <td className={num}>{formatCents(r.amount_cents)}</td>
              <td className={num}>{formatCents(r.tips_cents)}</td>
              <td className={num}>{formatCents(r.refunds_cents)}</td>
              <td className={num}>{formatCents(r.net_cents)}</td>
            </tr>
          ))}
          <tr className={total}>
            <td className="px-3 py-2">Total</td>
            <td className={num}>{t.payments}</td>
            <td className={num}>{formatCents(t.amount_cents)}</td>
            <td className={num}>{formatCents(t.tips_cents)}</td>
            <td className={num}>{formatCents(t.refunds_cents)}</td>
            <td className={num}>{formatCents(t.net_cents)}</td>
          </tr>
        </Table>
      )}
    </div>
  );
}

function ByStaff({ data }: { data: ReportMap["by-staff"] }) {
  const blank = data.unattributed;
  const anyBlank = Object.values(blank).some((v) => v > 0);
  return (
    <div className="space-y-3">
      <NotRecorded notes={data.not_recorded} />
      <Table
        head={["Staff member", ["Days on", true], ["Paid hours", true], ["Rostered", true], ["Voids", true], ["Discounts", true], ["Refunds", true], ["Items taken off", true], ["Timesheets", true]]}
      >
        {data.rows.map((r) => (
          <tr key={r.staff_id}>
            <td className="px-3 py-2">
              {r.name}
              {r.role && <span className="text-muted"> · {r.role}</span>}
              {!r.active && <span className="text-muted"> · inactive</span>}
            </td>
            <td className={num}>{r.days_worked}</td>
            <td className={num}>{formatHours(r.paid_minutes)}</td>
            <td className={num}>{formatHours(r.rostered_minutes)}</td>
            <td className={num}>{r.voids ? `${r.voids} · ${formatCents(r.voids_cents)}` : "–"}</td>
            <td className={num}>{r.discounts ? `${r.discounts} · ${formatCents(r.discounts_cents)}` : "–"}</td>
            <td className={num}>{r.refunds ? `${r.refunds} · ${formatCents(r.refunds_cents)}` : "–"}</td>
            <td className={num}>{r.items_removed || "–"}</td>
            <td className={num}>{r.timesheets_approved || "–"}</td>
          </tr>
        ))}
        {anyBlank && (
          <tr className="text-muted">
            <td className="px-3 py-2">No manager recorded</td>
            <td className={num} />
            <td className={num} />
            <td className={num} />
            <td className={num}>{blank.voids ? `${blank.voids} · ${formatCents(blank.voids_cents)}` : "–"}</td>
            <td className={num}>{blank.discounts ? `${blank.discounts} · ${formatCents(blank.discounts_cents)}` : "–"}</td>
            <td className={num}>{blank.refunds ? `${blank.refunds} · ${formatCents(blank.refunds_cents)}` : "–"}</td>
            <td className={num}>{blank.items_removed || "–"}</td>
            <td className={num} />
          </tr>
        )}
      </Table>
      <Empty show={data.rows.length === 0}>No staff on file.</Empty>
    </div>
  );
}

function ByShift({ data, timezone }: { data: ReportMap["by-shift"]; timezone: string }) {
  const t = data.totals;
  const time = (iso: string | null) => (iso ? formatClock(iso, timezone) : "–");
  return (
    <div className="space-y-4">
      <NotRecorded notes={data.not_recorded} />
      <Empty show={data.rows.length === 0}>No orders or payments in this range.</Empty>
      {data.rows.length > 0 && (
        <Table
          head={["Date", "Till", "First – last order", ["Orders", true], ["Paid sales", true], ["Cash", true], ["Card", true], ["Other", true], ["Tips", true], ["Refunds", true]]}
        >
          {data.rows.map((r) => (
            <tr key={`${r.business_date}|${r.device_id ?? ""}`}>
              <td className="px-3 py-2">{r.business_date}</td>
              <td className="px-3 py-2">{r.till}</td>
              <td className="px-3 py-2 text-muted">
                {time(r.first_order_at)} – {time(r.last_order_at)}
              </td>
              <td className={num}>
                {r.orders}
                {r.voided_orders > 0 && <span className="text-muted"> (+{r.voided_orders} voided)</span>}
              </td>
              <td className={num}>{formatCents(r.sales_cents)}</td>
              <td className={num}>{formatCents(r.cash_cents)}</td>
              <td className={num}>{formatCents(r.card_cents)}</td>
              <td className={num}>{formatCents(r.other_cents)}</td>
              <td className={num}>{formatCents(r.tips_cents)}</td>
              <td className={num}>{formatCents(r.refunds_cents)}</td>
            </tr>
          ))}
          <tr className={total}>
            <td className="px-3 py-2" colSpan={3}>
              Total
            </td>
            <td className={num}>{t.orders}</td>
            <td className={num}>{formatCents(t.sales_cents)}</td>
            <td className={num}>{formatCents(t.cash_cents)}</td>
            <td className={num}>{formatCents(t.card_cents)}</td>
            <td className={num}>{formatCents(t.other_cents)}</td>
            <td className={num}>{formatCents(t.tips_cents)}</td>
            <td className={num}>{formatCents(t.refunds_cents)}</td>
          </tr>
        </Table>
      )}
      <Card title="Who was at work (roster and time clock)">
        <Empty show={data.staff_hours.length === 0}>Nobody was rostered or clocked on in this range.</Empty>
        {data.staff_hours.length > 0 && <Hours rows={data.staff_hours} time={time} />}
      </Card>
    </div>
  );
}

function Hours({ rows, time }: { rows: HoursRow[]; time: (iso: string | null) => string }) {
  return (
    <Table head={["Date", "Staff member", "Rostered", "Clocked on – off", ["Breaks (min)", true], ["Paid hours", true]]}>
      {rows.map((r) => (
        <tr key={`${r.business_date}|${r.staff_id}`}>
          <td className="px-3 py-2">{r.business_date}</td>
          <td className="px-3 py-2">{r.name}</td>
          <td className="px-3 py-2 text-muted">
            {r.rostered_start ? `${time(r.rostered_start)} – ${time(r.rostered_end)}` : "Not rostered"}
          </td>
          <td className="px-3 py-2">
            {r.clock_in_at ? `${time(r.clock_in_at)} – ${r.still_on ? "still on" : time(r.clock_out_at)}` : "Didn't clock on"}
          </td>
          <td className={num}>{r.break_minutes}</td>
          <td className={num}>{formatHours(r.paid_minutes)}</td>
        </tr>
      ))}
    </Table>
  );
}

function Stat({ label, value, note }: { label: string; value: string; note: string }) {
  return (
    <div className="rounded-2xl border border-border bg-surface p-4">
      <p className="text-sm text-muted">{label}</p>
      <p className="mt-1 text-2xl font-semibold tabular-nums">{value}</p>
      <p className="mt-1 text-xs text-muted">{note}</p>
    </div>
  );
}
