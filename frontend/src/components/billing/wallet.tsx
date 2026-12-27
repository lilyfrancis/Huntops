import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Wallet as WalletIcon } from "lucide-react";
import { toast } from "sonner";
import { Badge } from "@/components/ui/badge";
import { Dialog, DialogContent, DialogTitle, DialogDescription } from "@/components/ui/dialog";
import { billingApi, applicationsApi } from "@/lib/api";
import { ApiError } from "@/lib/api-client";
import { cn } from "@/lib/utils";
import { useAuth } from "@/hooks/use-auth";
import { inApplications, planBeatsPacks } from "@/lib/plan-value";
import type { CreditPack } from "@/lib/types";

/** Roughly what a balance buys, in the thing people came here for.
 *
 * A number on its own is not information — nobody knows whether 240 is a
 * lot. What they want to know is how many jobs they can still act on.
 */
function money(pack: CreditPack): string {
  try {
    return new Intl.NumberFormat(undefined, {
      style: "currency",
      currency: pack.currency,
      maximumFractionDigits: 0,
    }).format(pack.price);
  } catch {
    // An unrecognised currency code should cost a symbol, not the dialog.
    return `${pack.currency} ${pack.price.toLocaleString()}`;
  }
}

interface WalletProps {
  /** "sidebar" is the full-width block in the nav; "compact" is the pill in
      the mobile top bar, where there is room for a number and nothing else. */
  variant?: "sidebar" | "compact";
}

export function Wallet({ variant = "sidebar" }: WalletProps) {
  const { user } = useAuth();
  const [open, setOpen] = useState(false);

  // A zero balance buys nothing at all, whatever an action happens to cost,
  // so it is the one case that needs no price list to be sure about. Shown
  // as a plain "0" it read as a status line and people walked past it; the
  // only way to buy anything was to find the Profile page and scroll.
  const empty = !user?.unlimited_credits && (user?.ai_credits ?? 0) <= 0;


  // Prices come from the server, and only when the wallet is opened — this
  // sits in the sidebar of every page and does not need to fetch on each.
  const { data: packs } = useQuery({
    queryKey: ["billing", "credit-packs"],
    queryFn: billingApi.creditPacks,
    enabled: open,
  });
  const { data: costs } = useQuery({
    queryKey: ["concierge", "allowance"],
    queryFn: applicationsApi.conciergeAllowance,
    enabled: open,
  });
  // Needed only to decide whether the rate claim below is true, so it is
  // fetched with the packs rather than on every page.
  const { data: creditCosts } = useQuery({
    queryKey: ["billing", "credit-costs"],
    queryFn: billingApi.creditCosts,
    enabled: open,
  });
  const { data: plans } = useQuery({
    queryKey: ["billing", "plans"],
    queryFn: billingApi.plans,
    enabled: open,
    retry: false,
  });

  const buy = useMutation({
    mutationFn: (code: string) => billingApi.buyCredits(code),
    onSuccess: ({ checkout_url }) => {
      window.location.href = checkout_url;
    },
    onError: (e) => toast.error(e instanceof ApiError ? e.message : "Couldn't start checkout"),
  });

  if (!user || user.role !== "job_seeker") return null;

  const applyCost = costs?.credit_cost ?? 15;
  const unlockCost = costs?.unlock_credit_cost ?? 5;
  const validityDays = creditCosts?.validity_days ?? 0;
  const validityLarge = creditCosts?.validity_days_large ?? validityDays;

  // Stated wherever the balance is, because the date is half of what a
  // balance is worth. Null means this one does not expire, which is true of
  // every account credited before expiry existed — they were told it never
  // would, and nothing is taken from them retroactively.
  const expiresOn =
    user?.credits_expire_at && !user.unlimited_credits && (user.ai_credits ?? 0) > 0
      ? new Date(user.credits_expire_at)
      : null;
  const expiryLabel = expiresOn
    ? expiresOn.toLocaleDateString(undefined, { day: "numeric", month: "long", year: "numeric" })
    : null;
  const betterOnAPlan = planBeatsPacks(plans, packs);
  const best = packs?.length
    ? packs.reduce((a, b) => (a.price / a.credits <= b.price / b.credits ? a : b))
    : null;

  return (
    <>
      {variant === "compact" ? (
        <button
          onClick={() => setOpen(true)}
          className={cn(
            "flex items-center gap-1.5 rounded-full px-2.5 py-1.5 text-sm font-semibold transition-colors",
            empty
              ? "bg-violet text-white hover:bg-violet-dark"
              : "border border-border bg-surface-2 text-violet-dark hover:bg-surface-3",
          )}
          aria-label={empty ? "No credits — get credits" : `${user.ai_credits} credits — open wallet`}
        >
          <WalletIcon className="h-4 w-4" strokeWidth={2} />
          {user.unlimited_credits ? "∞" : empty ? "Get credits" : user.ai_credits}
        </button>
      ) : (
        <button
          onClick={() => setOpen(true)}
          className={cn(
            "w-full rounded-lg px-3 py-2 text-left transition-colors",
            empty
              ? "bg-violet text-white hover:bg-violet-dark"
              : "bg-surface-2 hover:bg-surface-3",
          )}
        >
          <div className="flex items-center justify-between">
            <span
              className={cn(
                "text-[0.7rem] font-semibold uppercase tracking-wide",
                empty ? "text-white/80" : "text-ink-faint",
              )}
            >
              Credits
            </span>
            <span className={cn("text-sm font-bold", empty ? "text-white" : "text-violet-dark")}>
              {user.unlimited_credits ? "Unlimited" : user.ai_credits}
            </span>
          </div>
          <p className={cn("mt-0.5 text-[0.7rem]", empty ? "text-white/90" : "text-ink-faint")}>
            {user.unlimited_credits
              ? "No charge on this account"
              : empty
                ? "Get credits to unlock and apply"
                : "Tap to top up"}
          </p>
        </button>
      )}

      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="max-w-lg">
          <DialogTitle>Your credits</DialogTitle>
          <DialogDescription>
            Credits are how you act on a job: {unlockCost} to see one in full, {applyCost} to have us
            apply for you.{" "}
            {validityDays <= 0
              ? "Nothing expires."
              : validityLarge > validityDays
                ? `Credits last ${validityDays} days, or ${validityLarge} on the larger packs. Buying more extends the whole balance.`
                : `Credits last ${validityDays} days from the day you get them, and buying more extends the whole balance.`}
          </DialogDescription>

          <div className="flex items-center gap-3 rounded-xl border border-border bg-surface-2 p-4">
            <WalletIcon className="h-5 w-5 shrink-0 text-violet" />
            <div>
              <p className="text-2xl font-bold text-ink">
                {user.unlimited_credits ? "Unlimited" : user.ai_credits}
              </p>
              <p className="text-xs text-ink-muted">
                {expiryLabel && `Usable until ${expiryLabel} · `}
                {user.unlimited_credits
                  ? "This account is not charged for anything"
                  : `${inApplications(user.ai_credits, applyCost)} left`}
              </p>
            </div>
          </div>

          <div className="mt-2 space-y-2">
            {(packs ?? []).map((pack) => (
              <button
                key={pack.code}
                onClick={() => buy.mutate(pack.code)}
                disabled={buy.isPending}
                className="flex w-full items-center justify-between gap-3 rounded-xl border border-border bg-white p-3 text-left transition-colors hover:border-violet disabled:opacity-60"
              >
                <div className="min-w-0">
                  <p className="flex flex-wrap items-center gap-2 text-sm font-semibold text-ink">
                    {pack.credits.toLocaleString()} credits
                    {best?.code === pack.code && <Badge tone="good">Best value</Badge>}
                  </p>
                  <p className="text-xs text-ink-muted">
                  {inApplications(pack.credits, applyCost)}
                  {pack.validity_days > 0 && ` · usable for ${pack.validity_days} days`}
                </p>
                </div>
                <span className="shrink-0 text-sm font-bold text-ink">{money(pack)}</span>
              </button>
            ))}
            {open && !packs && <p className="text-sm text-ink-faint">Loading packs…</p>}
          </div>

          {/* The rate claim is made only when the arithmetic supports it.
              It was asserted outright, and on the live numbers it is false:
              Pro is 100 credits for the price of two hundred bought in a
              pack. A pricing claim a reader can disprove with a calculator
              is worth less than saying nothing. */}
          <p className="mt-3 text-xs text-ink-faint">
            {betterOnAPlan
              ? "A plan gives you credits every month at a better rate than buying a pack at a time. "
              : "A plan tops you up every month automatically, and adds matching, interview practice and outreach. "}
            <a href="/app/profile" className="text-violet underline">
              See plans
            </a>
          </p>
        </DialogContent>
      </Dialog>
    </>
  );
}
