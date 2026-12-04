// Dine-in tables in a real browser: an owner lays out the tables, a customer orders from a
// table's QR code on their phone, the till sees the table in use and picks it up, and the
// customer shows in the back office.

import { expect, test } from "@playwright/test";
import { setUpVenue, type Venue } from "./venue";

test.describe.configure({ mode: "serial" });

let venue: Venue;

test.beforeAll(async () => {
  venue = await setUpVenue();
});

test.afterAll(async () => {
  await venue?.admin.dispose();
});

test("tables are laid out, a customer orders from a table's code, the till sees it", async ({
  page,
  browser,
}) => {
  await page.goto("/admin");
  await page.getByLabel("Admin token").fill(process.env.E2E_ADMIN_TOKEN ?? "");
  await page.getByRole("button", { name: "Sign in" }).click();
  // Earlier test runs leave other venues behind: pick this one.
  const picker = page.getByRole("heading", { name: "Choose a location" });
  await expect(picker.or(page.getByRole("link", { name: "Tables" }))).toBeVisible({
    timeout: 60_000,
  });
  if (await picker.isVisible()) {
    const name = (await venue.admin.get("/admin/locations").then((r) => r.json())).find(
      (l: { id: string }) => l.id === venue.locationId,
    ).name as string;
    await page.getByRole("button", { name: new RegExp(name) }).click();
  }

  // The owner adds three patio tables in one go.
  await page.getByRole("link", { name: "Tables" }).click();
  await expect(page.getByRole("heading", { name: "Tables", exact: true })).toBeVisible({
    timeout: 60_000,
  });
  await page.getByLabel("Table", { exact: true }).fill("1-3");
  await page.getByLabel("Area (optional)").fill("Patio");
  await page.getByRole("button", { name: "Add", exact: true }).click();
  const row = (label: string) => page.getByRole("listitem").filter({ hasText: `Table ${label}` });
  await expect(row("3")).toBeVisible();
  await expect(page.getByRole("heading", { name: /Patio/ })).toBeVisible();

  // On paper: one card per table and nothing else from the page.
  await page.emulateMedia({ media: "print" });
  const sheet = page.locator(".qr-print");
  await expect(sheet.getByText("Scan to order from your phone")).toHaveCount(3);
  await expect(sheet.getByText("Table 2", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Add", exact: true })).toBeHidden();
  await page.emulateMedia({ media: "screen" });

  // Table 2's code is the storefront's address, seated at that table.
  await row("2").getByRole("button", { name: "QR code" }).click();
  const code = page.getByRole("dialog", { name: "Table 2" });
  await expect(code.getByRole("img", { name: "QR code for table 2" })).toBeVisible();
  const url = (await code.locator("p.font-mono").innerText()).trim();
  expect(url).toContain(`/order/${venue.locationId}?table=`);

  // A customer scans it and orders from their phone.
  const phone = await browser.newPage();
  await phone.goto(url);
  await expect(phone.getByRole("heading", { name: /Table 2/ })).toBeVisible({ timeout: 60_000 });
  await phone.getByRole("button", { name: /Garlic Naan/ }).first().click();
  await phone
    .getByRole("dialog", { name: "Garlic Naan" })
    .getByRole("button", { name: /Add to order/ })
    .click();
  await phone.getByRole("button", { name: "Checkout" }).click();
  await expect(phone.getByText("We'll bring your order to")).toBeVisible();
  await expect(phone.getByRole("button", { name: "delivery" })).toHaveCount(0);
  await phone.getByLabel("Name", { exact: true }).fill("Ada");
  await phone.getByLabel("Phone").fill("+61400000001");
  await phone.getByRole("button", { name: /^Place/ }).click();
  await expect(phone.getByRole("heading", { name: "Your order is in" })).toBeVisible({
    timeout: 60_000,
  });
  await expect(phone.getByText(/Table 2 · \$4\.50 to pay at the counter/)).toBeVisible();
  await phone.close();

  // It is already with the kitchen, as a table order.
  const kitchen = await venue.admin
    .get(`/locations/${venue.locationId}/kitchen`)
    .then((r) => r.json());
  expect(kitchen.map((t: { table_label: string; channel: string }) => [t.table_label, t.channel])).toEqual([
    ["2", "qr"],
  ]);

  // The till's floor shows table 2 in use; tapping its order picks it up.
  const till = await browser.newPage();
  await till.goto("/");
  await till.getByPlaceholder("K7QM-4XPA").fill(venue.pairingCode);
  await till.getByRole("button", { name: "Pair till" }).click();
  await till.getByRole("button", { name: "Tables", exact: true }).click();
  const floor = till.getByRole("dialog", { name: "Tables" });
  await expect(floor.getByText("1 of 3 in use")).toBeVisible({ timeout: 60_000 });
  await floor
    .getByRole("listitem")
    .filter({ hasText: "Table 2" })
    .getByRole("button", { name: /#\d+/ })
    .click();
  await expect(till.locator("aside").getByRole("heading", { name: /Table 2/ })).toBeVisible();
  await expect(till.locator("aside").getByText("Garlic Naan")).toBeVisible();

  // A free table starts a new dine-in order there.
  await till.getByRole("button", { name: "Tables", exact: true }).click();
  await till
    .getByRole("dialog", { name: "Tables" })
    .getByRole("button", { name: /Table 1\s*Free/ })
    .click();
  await expect(till.getByLabel("Table", { exact: true })).toHaveValue("1");
  await till.close();

  // The customer is now in the back office, with the order they placed.
  await code.getByRole("button", { name: "Close" }).click();
  await page.getByRole("link", { name: "Customers" }).click();
  await expect(page.getByRole("heading", { name: "Customers" })).toBeVisible({ timeout: 60_000 });
  const ada = page.getByRole("row").filter({ hasText: "Ada" });
  await expect(ada).toContainText("+61400000001");
  await ada.getByRole("button", { name: "Ada" }).click();
  await expect(page.getByRole("dialog", { name: /Ada: orders/ }).getByText(/table 2/)).toBeVisible();
});
