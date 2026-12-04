import { describe, expect, it } from "vitest";
import { expandLabels, isLocalOnly, qrMatrix, qrPath, tableOrderUrl } from "./qr";

describe("table QR codes", () => {
  const url = tableOrderUrl(
    "http://192.168.4.57:3000/",
    "01M7RYDA0G1NWK2ZX299FRM422",
    "01M7RYDA0G1NWK2ZX299FRM499",
  );

  it("points a phone at the storefront, seated at the table", () => {
    expect(url).toBe(
      "http://192.168.4.57:3000/order/01M7RYDA0G1NWK2ZX299FRM422?table=01M7RYDA0G1NWK2ZX299FRM499",
    );
  });

  it("draws a square code with the three finder patterns", () => {
    const m = qrMatrix(url);
    const n = m.length;
    expect(n).toBeGreaterThanOrEqual(21);
    expect(m.every((row) => row.length === n)).toBe(true);
    // A finder pattern: a dark 7x7 ring, a light ring inside it, a dark 3x3 centre.
    const finder = (top: number, left: number) =>
      [0, 6].every((i) => m[top + i].slice(left, left + 7).every(Boolean)) &&
      m[top + 1].slice(left + 1, left + 6).every((dark) => !dark) &&
      m[top + 3][left + 3];
    expect(finder(0, 0) && finder(0, n - 7) && finder(n - 7, 0)).toBe(true);
    expect(m[n - 1][n - 1] && m[n - 2][n - 2] && m[n - 3][n - 3]).toBe(false); // no fourth
  });

  it("is the same code every time, and a different one per table", () => {
    expect(qrPath(qrMatrix(url))).toBe(qrPath(qrMatrix(url)));
    expect(qrPath(qrMatrix(url))).not.toBe(qrPath(qrMatrix(`${url}X`)));
    expect(qrPath([[true, false]], 4)).toBe("M4 4h1v1h-1z");
  });

  it("knows an address a phone can't open", () => {
    expect(isLocalOnly("http://localhost:3000")).toBe(true);
    expect(isLocalOnly("http://127.0.0.1:3000")).toBe(true);
    expect(isLocalOnly("not an address")).toBe(true);
    expect(isLocalOnly("http://192.168.4.57:3000")).toBe(false);
    expect(isLocalOnly("https://order.example.com.au")).toBe(false);
  });

  it("expands a range of table numbers", () => {
    expect(expandLabels("1-4")).toEqual(["1", "2", "3", "4"]);
    expect(expandLabels(" 10 - 12 ")).toEqual(["10", "11", "12"]);
    expect(expandLabels("Patio 3")).toEqual(["Patio 3"]);
    expect(expandLabels("5-2")).toEqual([]);
    expect(expandLabels("1-100")).toEqual([]);
    expect(expandLabels("  ")).toEqual([]);
  });
});
