/**
 * What a plan or a pack actually costs per credit.
 *
 * These numbers were written into the UI as prose in three places — "100
 * credits", "about 20 applications a month", "a plan gives you credits at a
 * better rate than a pack" — and the server has sent the real figures all
 * along. PlanOut carries `credits` with a comment saying this drift
 * happened once before. It happened again: the live plans are 100 and 500
 * credits while the landing page still promised 20 and 65 applications,
 * and the wallet claimed a rate advantage that the arithmetic does not
 * support.
 *
 * So nothing here is written down. Every figure is derived from what the
 * server says it will charge.
 */

import type { CreditPack, Plan } from "./types";

/** Credits a plan or pack gives, in applications, rounded down. */
export function inApplications(credits: number, costPerApply: number): string {
  if (!costPerApply) return `${credits.toLocaleString()} credits`;
  const n = Math.floor(credits / costPerApply);
  if (n === 0) return "not enough for an application";
  return `about ${n} application${n === 1 ? "" : "s"}`;
}

/** Price per credit; Infinity for anything that gives none, so it never wins. */
export function perCredit(item: { price: number; credits: number }): number {
  return item.credits > 0 ? item.price / item.credits : Number.POSITIVE_INFINITY;
}

/**
 * Whether subscribing really is cheaper per credit than the best pack.
 *
 * The wallet asserted this outright. On the live numbers it is false —
 * Pro is ₦7,500 for 100 credits where a pack is ₦52,500 for 1,500, so the
 * plan costs more than twice as much per credit. A pricing claim a reader
 * can check with a calculator is worth less than saying nothing.
 *
 * Returns false when either side is unknown, so the claim is only ever made
 * on numbers we have.
 */
export function planBeatsPacks(plans: Plan[] | undefined, packs: CreditPack[] | undefined): boolean {
  const paidPlans = (plans ?? []).filter((p) => p.tier !== "free" && p.credits > 0);
  const buyable = (packs ?? []).filter((p) => p.credits > 0);
  if (!paidPlans.length || !buyable.length) return false;

  const bestPlan = Math.min(...paidPlans.map(perCredit));
  const bestPack = Math.min(...buyable.map(perCredit));
  return bestPlan < bestPack;
}
