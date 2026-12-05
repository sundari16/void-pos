"use client";

import { useMemo } from "react";
import { createRosterApi, type RosterApi } from "@/lib/rosterApi";
import { SIGNED_OUT_NOTICE, useAdmin } from "./AdminProvider";

/** The roster, time clock and timesheet calls for the signed-in admin. Like the rest of the
 * back office, a 401 means the token stopped working: back to sign in. */
export function useRosterApi(): RosterApi {
  const { token, signOut } = useAdmin();
  return useMemo(() => {
    if (!token) throw new Error("useRosterApi needs a signed-in admin");
    return createRosterApi(token, async (input, init) => {
      const res = await fetch(input, init);
      if (res.status === 401) signOut(SIGNED_OUT_NOTICE);
      return res;
    });
  }, [token, signOut]);
}
