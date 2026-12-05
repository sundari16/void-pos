import { describe, expect, it } from "vitest";
import {
  deliveryAppDraft,
  orderHeading,
  payFields,
  placeFields,
} from "./deliveryApp";

describe("deliveryAppDraft", () => {
  it("needs a platform and a code", () => {
    expect(deliveryAppDraft(null, "A1", "")).toEqual({
      error: "Pick the delivery app.",
    });
    expect("error" in deliveryAppDraft("menulog", "   ", "")).toBe(true);
  });
  it("tidies the code and name", () => {
    expect(deliveryAppDraft("uber_eats", "  UE   7Q2K ", " Sam ")).toEqual({
      draft: { platform: "uber_eats", code: "UE 7Q2K", customer: "Sam" },
    });
  });
  it("refuses a code too long for the order label", () => {
    expect("error" in deliveryAppDraft("doordash", "x".repeat(41), "")).toBe(
      true,
    );
  });
});

describe("placing and settling", () => {
  const app = { platform: "doordash" as const, code: "DD-9", customer: "" };
  it("places on the aggregator channel as a delivery", () => {
    expect(placeFields(app)).toEqual({
      channel: "aggregator",
      fulfillment: "delivery",
      table_label: "DD-9",
      customer_note: null,
    });
  });
  it("is paid by the platform with the code as its reference, no tip", () => {
    expect(payFields(app, 1850)).toEqual({
      method: "delivery_app",
      platform: "doordash",
      external_ref: "DD-9",
      amount_cents: 1850,
      tip_cents: 0,
    });
  });
});

describe("orderHeading", () => {
  it("names the platform and code, else the table", () => {
    const app = { platform: "menulog" as const, label: "Menulog", code: "M-1" };
    expect(orderHeading({ table_label: "M-1", delivery_app: app })).toBe(
      "Menulog M-1",
    );
    expect(orderHeading({ table_label: "5", delivery_app: null })).toBe(
      "Table 5",
    );
    expect(orderHeading({ table_label: null })).toBe("Order");
  });
});
