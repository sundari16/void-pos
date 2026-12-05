"use client";

import { useMemo } from "react";
import { SIGNED_OUT_NOTICE, useAdmin } from "@/components/admin/AdminProvider";
import { createMarketingApi, type MarketingApi } from "@/lib/marketing";

/** The marketing calls with the admin's token; a 401 signs the admin out like every other call. */
export function useMarketingApi(): MarketingApi | null {
  const { token, signOut } = useAdmin();
  return useMemo(
    () =>
      token
        ? createMarketingApi(token, async (input, init) => {
            const res = await fetch(input, init);
            if (res.status === 401) signOut(SIGNED_OUT_NOTICE);
            return res;
          })
        : null,
    [token, signOut],
  );
}
