// QR codes for the tables: the code is the storefront's address with the table's id, so a
// customer's phone opens the menu already seated at that table.

import qrcode from "qrcode-generator";

/** The modules of the QR code for `text`, row by row; true is a dark module. */
export function qrMatrix(text: string): boolean[][] {
  const qr = qrcode(0, "M");
  qr.addData(text);
  qr.make();
  const size = qr.getModuleCount();
  return Array.from({ length: size }, (_, row) =>
    Array.from({ length: size }, (_, col) => qr.isDark(row, col)),
  );
}

/** One SVG path that draws every dark module as a unit square, `quiet` modules in. */
export function qrPath(matrix: boolean[][], quiet = 4): string {
  let path = "";
  matrix.forEach((row, y) =>
    row.forEach((dark, x) => {
      if (dark) path += `M${x + quiet} ${y + quiet}h1v1h-1z`;
    }),
  );
  return path;
}

/** Where a table's code sends the phone: the storefront, seated at the table. */
export function tableOrderUrl(base: string, locationId: string, tableId: string): string {
  const origin = base.trim().replace(/\/+$/, "");
  return `${origin}/order/${encodeURIComponent(locationId)}?table=${encodeURIComponent(tableId)}`;
}

/** A phone can't open an address that only means "this computer". */
export function isLocalOnly(base: string): boolean {
  try {
    const host = new URL(base.trim()).hostname;
    return host === "localhost" || host === "[::1]" || host.startsWith("127.");
  } catch {
    return true; // not an address at all
  }
}

/** "1-12" adds tables 1 to 12; anything else is one table's label. At most 60 at once. */
export function expandLabels(input: string): string[] {
  const text = input.trim().replace(/\s+/g, " ");
  const range = /^(\d{1,3})\s?-\s?(\d{1,3})$/.exec(text);
  if (!range) return text ? [text] : [];
  const from = Number(range[1]);
  const to = Number(range[2]);
  if (to < from || to - from >= 60) return [];
  return Array.from({ length: to - from + 1 }, (_, i) => String(from + i));
}
