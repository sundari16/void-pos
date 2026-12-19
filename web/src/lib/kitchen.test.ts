import { describe, expect, it } from "vitest";
import { destination, newTickets, sourceLabel, urgency, waitMinutes } from "./kitchen";
import type { KitchenTicket } from "./types";

function ticket(orderId: string): KitchenTicket {
  return {
    order_id: orderId,
    order_number: 1000,
    channel: "pos",
    fulfillment: "dine_in",
    table_label: null,
    customer_note: null,
    sent_at: "2026-12-04T08:00:00Z",
    added: false,
    lines: [],
  };
}

describe("waitMinutes", () => {
  const sent = "2026-12-04T08:00:00Z";
  const at = (iso: string) => Date.parse(iso);

  it("counts whole minutes since the ticket reached the kitchen", () => {
    expect(waitMinutes(sent, at("2026-12-04T08:00:59Z"))).toBe(0);
    expect(waitMinutes(sent, at("2026-12-04T08:12:30Z"))).toBe(12);
  });

  it("is never negative when the screen's clock is behind the server's", () => {
    expect(waitMinutes(sent, at("2026-12-04T07:59:00Z"))).toBe(0);
  });
});

describe("urgency", () => {
  it("is due from 10 minutes and late from 20", () => {
    expect([0, 9, 10, 19, 20, 45].map(urgency)).toEqual([
      "fresh",
      "fresh",
      "due",
      "due",
      "late",
      "late",
    ]);
  });
});

describe("destination", () => {
  it("names the table when there is one, else how the food leaves", () => {
    expect(destination({ table_label: "12", fulfillment: "dine_in" })).toBe("Table 12");
    expect(destination({ table_label: null, fulfillment: "dine_in" })).toBe("Dine in");
    expect(destination({ table_label: null, fulfillment: "pickup" })).toBe("Takeaway");
    expect(destination({ table_label: null, fulfillment: "delivery" })).toBe("Delivery");
  });

  it("names a delivery-app order by the app's code, not as a table", () => {
    const delivery_app = { platform: "uber_eats" as const, label: "Uber Eats", code: "TEST1" };
    expect(destination({ table_label: "TEST1", fulfillment: "delivery", delivery_app })).toBe(
      "Order TEST1",
    );
  });
});

describe("sourceLabel", () => {
  it("names orders that didn't come from a till", () => {
    expect(sourceLabel("pos")).toBeNull();
    expect(sourceLabel("web")).toBe("Online");
    expect(sourceLabel("voice")).toBe("Phone");
    expect(sourceLabel("aggregator")).toBe("Delivery app");
  });
});

describe("newTickets", () => {
  it("lists orders that weren't on screen at the last look", () => {
    const before = new Set(["A", "B"]);
    expect(newTickets(before, [ticket("A"), ticket("C")])).toEqual(["C"]);
    expect(newTickets(before, [ticket("A"), ticket("B")])).toEqual([]);
    expect(newTickets(new Set(), [])).toEqual([]);
  });
});
