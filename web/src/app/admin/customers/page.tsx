"use client";

import { useEffect, useId, useState } from "react";
import { useAdminLocation } from "@/components/admin/AdminProvider";
import { useMarketingApi } from "@/components/admin/useMarketingApi";
import { Badge, Dialog, ErrorNote, inputClass, PageHeader, smallButton } from "@/components/admin/ui";
import { errorDetail, type AdminApi } from "@/lib/adminApi";
import type { CustomerOut, OrderSummary } from "@/lib/adminTypes";
import { formatCents } from "@/lib/money";

/** "2026-12-04" as "4 Dec 2026", without shifting it through a time zone. */
function formatDay(day: string): string {
  const [y, m, d] = day.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d)).toLocaleDateString("en-AU", {
    day: "numeric",
    month: "short",
    year: "numeric",
    timeZone: "UTC",
  });
}

export default function CustomersPage() {
  const { api, location } = useAdminLocation();
  const [search, setSearch] = useState("");
  const [customers, setCustomers] = useState<CustomerOut[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [showing, setShowing] = useState<CustomerOut | null>(null);
  const marketing = useMarketingApi();
  const uid = useId();

  // Search as the owner types, a moment after they stop; a slower answer to an earlier
  // search never replaces a later one.
  useEffect(() => {
    let current = true;
    const timer = setTimeout(
      () => {
        api
          .customers(location.id, search)
          .then((list) => {
            if (!current) return;
            setCustomers(list);
            setError(null);
          })
          .catch((err) => current && setError(errorDetail(err)));
      },
      search ? 250 : 0,
    );
    return () => {
      current = false;
      clearTimeout(timer);
    };
  }, [api, location.id, search]);

  async function setOptIn(customer: CustomerOut, optIn: boolean) {
    if (!marketing) return;
    try {
      const out = await marketing.setOptIn(customer.id, optIn);
      setCustomers(
        (list) =>
          list?.map((c) => (c.id === customer.id ? { ...c, marketing_opt_in: out.opt_in } : c)) ??
          null,
      );
      setError(null);
    } catch (err) {
      setError(errorDetail(err));
    }
  }

  return (
    <div className="space-y-4">
      <PageHeader title="Customers" />
      <p className="text-sm text-muted">
        Everyone who has left their details with an order here, online or from a table&apos;s
        code, the most recent first. A customer is recognised by their phone number, then their
        email.
      </p>
      <div>
        <label htmlFor={`${uid}-search`} className="sr-only">
          Search customers
        </label>
        <input
          id={`${uid}-search`}
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="Search by name, phone or email"
          className={`${inputClass} max-w-md`}
        />
      </div>

      {error && <ErrorNote>{error}</ErrorNote>}
      {!customers && !error && <p className="text-sm text-muted">Loading…</p>}
      {customers?.length === 0 && (
        <p className="text-sm text-muted">
          {search.trim()
            ? "No customer matches that."
            : "No customers yet. They appear here once someone orders online or from a table's code."}
        </p>
      )}
      {customers && customers.length > 0 && (
        <section className="overflow-x-auto rounded-2xl border border-border bg-surface">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-border text-xs uppercase tracking-wide text-muted">
              <tr>
                <th className="px-4 py-2.5 font-semibold">Customer</th>
                <th className="px-4 py-2.5 font-semibold">Contact</th>
                <th className="px-4 py-2.5 text-right font-semibold">Orders</th>
                <th className="px-4 py-2.5 font-semibold">Last order</th>
                <th className="px-4 py-2.5 text-right font-semibold">Points</th>
                <th className="px-4 py-2.5 font-semibold">Offers</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {customers.map((c) => (
                <tr key={c.id}>
                  <td className="px-4 py-2.5">
                    <button
                      onClick={() => setShowing(c)}
                      className="font-semibold text-accent hover:underline"
                    >
                      {c.name || "No name"}
                    </button>{" "}
                    {c.marketing_opt_in ? (
                      <Badge tone="good">Offers OK</Badge>
                    ) : (
                      <Badge tone="neutral">No offers</Badge>
                    )}
                  </td>
                  <td className="px-4 py-2.5 text-muted">
                    {[c.phone, c.email].filter(Boolean).join(" · ") || "None"}
                  </td>
                  <td className="px-4 py-2.5 text-right tabular-nums">{c.orders}</td>
                  <td className="px-4 py-2.5">
                    {c.last_order_date ? formatDay(c.last_order_date) : "Never"}
                  </td>
                  <td className="px-4 py-2.5 text-right tabular-nums">{c.loyalty_balance}</td>
                  <td className="px-4 py-2.5">
                    {c.marketing_opt_in && (
                      <button
                        onClick={() => setOptIn(c, false)}
                        className={smallButton}
                        aria-label={`Stop offers to ${c.name || "this customer"}`}
                      >
                        Opt out
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}

      {showing && (
        <History
          api={api}
          locationId={location.id}
          customer={showing}
          onClose={() => setShowing(null)}
        />
      )}
    </div>
  );
}

function History({
  api,
  locationId,
  customer,
  onClose,
}: {
  api: AdminApi;
  locationId: string;
  customer: CustomerOut;
  onClose: () => void;
}) {
  const [orders, setOrders] = useState<OrderSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let current = true;
    api
      .customerOrders(customer.id, locationId)
      .then((list) => current && setOrders(list))
      .catch((err) => current && setError(errorDetail(err)));
    return () => {
      current = false;
    };
  }, [api, customer.id, locationId]);

  return (
    <Dialog title={`${customer.name || "Customer"}: orders`} onClose={onClose}>
      {error && <ErrorNote>{error}</ErrorNote>}
      {!orders && !error && <p className="text-sm text-muted">Loading…</p>}
      {orders?.length === 0 && <p className="text-sm text-muted">No orders.</p>}
      <ul className="divide-y divide-border">
        {orders?.map((o) => (
          <li key={o.id} className="flex items-center justify-between gap-3 py-2 text-sm">
            <span>
              <span className="font-semibold">#{o.order_number}</span>{" "}
              <span className="text-muted">
                {formatDay(o.business_date)} ·{" "}
                {o.table_label ? `table ${o.table_label}` : o.fulfillment.replace("_", "-")} ·{" "}
                {o.state}
              </span>
            </span>
            <span className="font-semibold tabular-nums">{formatCents(o.total_cents)}</span>
          </li>
        ))}
      </ul>
    </Dialog>
  );
}
