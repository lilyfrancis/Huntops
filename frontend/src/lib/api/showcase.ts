import { api } from "../api-client";
import type { Job } from "../types";

export interface ShowcaseCounts {
  open_jobs: number;
  with_salary: number;
  you_can_apply_to: number;
}

export interface Showcase {
  featured: Job | null;
  /** The advert pointed at a role that has since been taken down. Said out
   *  loud rather than silently swapped for another job. */
  featured_expired: boolean;
  jobs: Job[];
  counts: ShowcaseCounts;
  /** Pro's credits divided by what one application costs. Derived server
   *  side, never written into the page. */
  applications_per_plan: number;
  free_reveals: number;
}

export const showcaseApi = {
  landing: (jobId?: string | null, market?: string | null) => {
    const q = new URLSearchParams();
    if (jobId) q.set("job", jobId);
    if (market) q.set("market", market);
    const qs = q.toString();
    return api.get<Showcase>(`/api/showcase${qs ? `?${qs}` : ""}`);
  },
};
