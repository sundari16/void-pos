import type { DeliveryApp } from "@/lib/types";

/** The platform an order came from (Uber Eats, DoorDash, Menulog). */
export function AppBadge({ app }: { app?: DeliveryApp | null }) {
  if (!app) return null;
  return (
    <span className="rounded-full bg-sky-100 px-2 py-0.5 text-xs font-semibold text-sky-800 dark:bg-sky-950/50 dark:text-sky-300">
      {app.label}
    </span>
  );
}
