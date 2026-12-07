// One TanStack Query client for the whole app. Reads are not retried behind the user's back
// (a failed load shows its error with "Try again"), and a tab regaining focus does not refetch:
// screens that need fresh numbers poll or listen to live events already.
import { QueryClient } from "@tanstack/react-query";

export const queryClient = new QueryClient({
  defaultOptions: {
    queries: { retry: false, refetchOnWindowFocus: false, refetchOnReconnect: false, staleTime: 0, gcTime: 5 * 60_000 },
    mutations: { retry: false },
  },
});

/** Turns hook dependencies into a query key that hashes faithfully (URLSearchParams and Dates as text). */
export function keyPart(v: unknown): unknown {
  if (v instanceof URLSearchParams) return `?${v.toString()}`;
  if (v instanceof Date) return v.toISOString();
  if (typeof v === "function") return v.toString();
  if (Array.isArray(v)) return v.map(keyPart);
  return v;
}
