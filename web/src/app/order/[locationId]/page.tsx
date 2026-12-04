import { Storefront } from "@/components/online/Storefront";

// Next passes params as promises; unwrap them here and hand the ids to the client
// storefront. `?table=` is what a table's QR code adds: the customer orders to that table.
export default async function StorefrontPage({
  params,
  searchParams,
}: {
  params: Promise<{ locationId: string }>;
  searchParams: Promise<{ table?: string | string[] }>;
}) {
  const { locationId } = await params;
  const { table } = await searchParams;
  const tableId = Array.isArray(table) ? table[0] : table;
  return <Storefront locationId={locationId} tableId={tableId || undefined} />;
}
