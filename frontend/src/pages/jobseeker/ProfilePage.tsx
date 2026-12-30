import { useEffect } from "react";
import { useForm } from "react-hook-form";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useSearchParams } from "react-router-dom";
import { toast } from "sonner";
import { PageHeader } from "@/components/layout/page-header";
import { Card, CardContent, CardHeader, CardTitle, CardDescription, CardFooter } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { Badge } from "@/components/ui/badge";
import { trackPurchase } from "@/lib/analytics";
import { useAuth } from "@/hooks/use-auth";
import { authApi } from "@/lib/api";
import { billingApi } from "@/lib/api";
import { WhatsAppConnect } from "@/components/profile/whatsapp-connect";
import { ApiError } from "@/lib/api-client";

interface ProfileFormValues {
  full_name: string;
  home_market: string;
  positioning_statement: string;
  whatsapp_number: string;
}

/* Names and blurbs only. The price is served with the plan, because the real
   figure lives on the Paystack plan and a copy in here would eventually
   disagree with what the card is actually charged. */
const TIER_COPY: Record<"pro" | "elite", { name: string; blurb: string }> = {
  // No credit figures here. They were written in as "100 credits" and "500
  // credits", which is true only until somebody resizes a plan — and the
  // landing page, which had its own copy, was already a year out of step.
  // The count is appended from what the server says it grants.
  pro: { name: "Pro", blurb: "Geo-aware matching, interview practice, negotiation coach" },
  elite: { name: "Elite", blurb: "Everything in Pro + Autopilot" },
};

/* Ordered cheapest-first so a plan can be compared against the current one.
   Labelling a downgrade "Upgrade to Pro" — which is what an Elite user saw —
   is the kind of wrong word that makes someone distrust the whole page. */
const TIER_RANK: Record<string, number> = { free: 0, pro: 1, elite: 2 };

function formatPrice(amount: number, currency: string): string {
  try {
    return new Intl.NumberFormat(undefined, {
      style: "currency",
      currency,
      maximumFractionDigits: amount % 1 === 0 ? 0 : 2,
    }).format(amount);
  } catch {
    // An unrecognised currency code throws rather than degrading, and a
    // pricing card that crashes the page is worse than an unstyled number.
    return `${amount.toLocaleString()} ${currency}`;
  }
}

export function ProfilePage() {
  const { user, setUser, refreshUser } = useAuth();
  const queryClient = useQueryClient();
  const [searchParams, setSearchParams] = useSearchParams();

  const { data: billing } = useQuery({ queryKey: ["billing", "status"], queryFn: billingApi.status });

  /* Paystack redirects here after payment. The redirect proves nothing — a
     user could type this URL — so entitlement waits for the signed webhook,
     and all this does is say so and re-check until it lands.

     All three markers, not one. A subscription returns ?billing, a plan
     pass returns ?pass and a credit top-up returns ?credits, and listening
     only for the first meant the two paths that actually take money landed
     on a page that said nothing had happened — and never refreshed, so the
     Purchase event below never had new data to fire on.

     Re-checked several times rather than once. A card clears in a second
     and a bank transfer does not; a single early look reports failure for
     a payment that is merely slower than a card. */
  useEffect(() => {
    // Paystack sends the buyer back with their reference. Claim it on that
    // alone, and not on the marker we put in the callback URL: Paystack
    // returned to ?trxref=…&reference=… with that marker gone, so a claim
    // behind it never ran and the credits never arrived. What the buyer
    // came back with is the reference; everything else is decoration.
    const reference = searchParams.get("reference") ?? searchParams.get("trxref");
    const marker = ["pass", "billing", "credits"].find(
      (key) => searchParams.get(key) === "processing",
    );
    if (!reference && !marker) return;

    toast.success(
      marker === "credits" || !marker
        ? "Payment received — your credits will land in a moment"
        : "Payment received — your plan will activate in a moment",
    );

    if (reference) {
      billingApi
        .claim(reference)
        .then((r) => {
          refreshUser();
          queryClient.invalidateQueries({ queryKey: ["billing", "status"] });
          if (r.granted > 0) toast.success(`${r.granted} credits added.`);
        })
        .catch(() => {
          // Not an error the buyer should see: the webhook may still
          // deliver, and the polling below is already watching for it.
        });
    }

    // Spread out rather than evenly spaced: most payments confirm in the
    // first few seconds, and the later looks are there for a transfer that
    // takes its time, without polling the API for a minute to find out.
    const timers = [2000, 5000, 10000, 20000, 40000].map((after) =>
      setTimeout(() => {
        refreshUser();
        queryClient.invalidateQueries({ queryKey: ["billing", "status"] });
      }, after),
    );

    // Clear what Paystack appended as well as our own marker, so a refresh
    // does not look like a second payment.
    ["reference", "trxref", ...(marker ? [marker] : [])].forEach((k) =>
      searchParams.delete(k),
    );
    setSearchParams(searchParams, { replace: true });
    return () => timers.forEach(clearTimeout);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  /* Purchase is reported once the server says the plan is live, not when
     Paystack redirects here. The redirect is a URL anybody can type, as the
     effect above says — counting it would teach the ad platform to find
     more people who open a payment page and close it.

     Keyed on the plan so an upgrade from Pro to Elite is its own purchase,
     and recorded in localStorage so a page refresh does not report it
     twice. */
  useEffect(() => {
    const plan = billing?.plans?.find((p) => p.tier === user?.subscription_tier);
    if (!user || user.subscription_tier === "free" || !plan) return;
    const key = `jobquick:purchase-reported:${user.id}:${user.subscription_tier}`;
    try {
      if (localStorage.getItem(key)) return;
      localStorage.setItem(key, "1");
    } catch {
      // Storage unavailable. Reporting a duplicate is better than never
      // reporting a sale at all.
    }
    trackPurchase(plan.price, plan.currency);
  }, [user, billing]);

  const { register, handleSubmit, formState: { isSubmitting, isDirty } } = useForm<ProfileFormValues>({
    defaultValues: {
      full_name: user?.full_name ?? "",
      home_market: user?.home_market ?? "",
      positioning_statement: user?.positioning_statement ?? "",
      whatsapp_number: user?.whatsapp_number ?? "",
    },
  });

  const onSubmit = async (values: ProfileFormValues) => {
    try {
      const updated = await authApi.updateProfile(values);
      setUser(updated);
      toast.success("Profile updated");
    } catch (e) {
      toast.error(e instanceof ApiError ? e.message : "Couldn't save");
    }
  };

  const checkoutMutation = useMutation({
    mutationFn: (tier: "pro" | "elite") => billingApi.checkoutSession(tier),
    onSuccess: (result) => {
      window.location.href = result.checkout_url;
    },
    onError: () => toast.error("Couldn't start checkout — billing may not be configured yet"),
  });

  const cancelMutation = useMutation({
    mutationFn: billingApi.cancel,
    onSuccess: () => {
      toast.success("Subscription cancelled — you keep your plan until the period you've paid for ends");
      queryClient.invalidateQueries({ queryKey: ["billing", "status"] });
    },
    onError: (e) => toast.error(e instanceof ApiError ? e.message : "Couldn't cancel"),
  });

  const portalMutation = useMutation({
    mutationFn: billingApi.portal,
    onSuccess: (result) => {
      window.location.href = result.portal_url;
    },
    onError: () => toast.error("Couldn't open billing portal"),
  });

  if (!user) return null;

  return (
    <div className="space-y-6">
      <PageHeader eyebrow="Account" title="Profile" description="How JobQuick AI scores and pitches on your behalf." />

      <Card>
        <CardHeader>
          <CardTitle>Details</CardTitle>
          <CardDescription>Home market drives the geo-fit boost; positioning steers outreach tone.</CardDescription>
        </CardHeader>
        <form onSubmit={handleSubmit(onSubmit)}>
          <CardContent className="space-y-4">
            <div className="space-y-1.5">
              <Label htmlFor="full_name">Full name</Label>
              <Input id="full_name" {...register("full_name")} />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="home_market">Home market</Label>
              <Input id="home_market" placeholder="e.g. Nigeria, Philippines" {...register("home_market")} />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="whatsapp_number">WhatsApp number (optional)</Label>
              <Input id="whatsapp_number" placeholder="e.g. +234 803 123 4567" {...register("whatsapp_number")} />
              <p className="text-xs text-ink-faint">
                Include the country code. Only used for your daily digest, if you choose WhatsApp
                for it in{" "}
                <Link to="/app/autopilot" className="text-accent-strong hover:underline">
                  preferences
                </Link>
                .
              </p>
              <WhatsAppConnect />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="positioning_statement">Positioning statement (optional)</Label>
              <Textarea
                id="positioning_statement"
                placeholder="e.g. pivoting from sales into RevOps"
                rows={2}
                {...register("positioning_statement")}
              />
            </div>
          </CardContent>
          <CardFooter>
            <Button type="submit" size="sm" disabled={isSubmitting || !isDirty}>
              {isSubmitting ? "Saving…" : "Save changes"}
            </Button>
          </CardFooter>
        </form>
      </Card>

      <Card>
        <CardHeader className="flex-row items-center justify-between">
          <div>
            <CardTitle>Billing</CardTitle>
            <CardDescription>{user.ai_credits} credits remaining</CardDescription>
          </div>
          <Badge tone={user.subscription_tier === "elite" ? "accent" : "neutral"}>{user.subscription_tier}</Badge>
        </CardHeader>
        {billing?.tier_expires_at && (
          /* A pass that quietly stops working is the worst version of this.
             The date is the whole deal, so it is stated before the cards
             rather than left for somebody to discover on the day. */
          <p className="px-6 pb-2 text-xs text-ink-muted">
            Your {user.subscription_tier} access runs until{" "}
            <strong className="text-ink">
              {new Date(billing.tier_expires_at).toLocaleDateString(undefined, {
                day: "numeric",
                month: "long",
                year: "numeric",
              })}
            </strong>
            . Buying again adds to what is left — you lose nothing by renewing early.
          </p>
        )}
        <CardContent className="grid gap-3 sm:grid-cols-2">
          {(billing?.plans ?? []).map((plan) => {
            const copy = TIER_COPY[plan.tier as "pro" | "elite"];
            if (!copy) return null;
            const isCurrent = user.subscription_tier === plan.tier;
            return (
              <div key={plan.tier} className="rounded-lg border border-border bg-surface-2 p-4">
                <div className="mb-1 flex items-baseline justify-between">
                  <span className="font-mono text-sm font-semibold text-ink">{copy.name}</span>
                  <span className="font-mono text-sm text-accent-strong">
                    {formatPrice(plan.price, plan.currency)}
                    {plan.renews ? "/mo" : ` / ${plan.pass_days} days`}
                  </span>
                </div>
                <p className="mb-3 text-xs text-ink-muted">
                  {copy.blurb}, {plan.credits.toLocaleString()} credits
                  {plan.renews ? " a month" : ` for ${plan.pass_days} days`}
                </p>
                <Button
                  size="sm"
                  variant={isCurrent ? "outline" : "solid"}
                  className="w-full"
                  disabled={isCurrent || !plan.available || checkoutMutation.isPending}
                  onClick={() => checkoutMutation.mutate(plan.tier as "pro" | "elite")}
                >
                  {isCurrent
                    ? "Current plan"
                    : !plan.available
                      ? "Not available yet"
                      : TIER_RANK[plan.tier] > TIER_RANK[user.subscription_tier]
                        ? `Upgrade to ${copy.name}`
                        : `Switch to ${copy.name}`}
                </Button>
              </div>
            );
          })}
        </CardContent>
        {/* Keyed on the subscription, not the tier: someone who cancelled is
            still on their paid tier until the period ends, but has nothing
            left to manage or cancel. */}
        {billing?.has_subscription && (
          <CardFooter>
            <Button size="sm" variant="outline" onClick={() => portalMutation.mutate()} disabled={portalMutation.isPending}>
              Update card
            </Button>
            <Button size="sm" variant="danger" onClick={() => cancelMutation.mutate()} disabled={cancelMutation.isPending}>
              {cancelMutation.isPending ? "Cancelling…" : "Cancel subscription"}
            </Button>
          </CardFooter>
        )}
      </Card>
    </div>
  );
}
