import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { Check } from "lucide-react";
import { Reveal } from "@/components/landing/reveal";
import { Card, CardContent, CardFooter, CardHeader, CardTitle } from "@/components/ui/card";
import { useAuth } from "@/hooks/use-auth";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { billingApi } from "@/lib/api";

/* Prices are served, never written here. This page and the app each had their
   own copy and they drifted — it advertised $29/$79 while the app charged
   $24/$89, which reads as a bait and switch. The fallbacks below only show if
   the API is unreachable, and say so rather than inventing a number. */
function usePrices() {
  const { data } = useQuery({ queryKey: ["billing", "plans"], queryFn: billingApi.plans, retry: false });
  return data;
}

function formatPrice(amount: number, currency: string): string {
  try {
    return new Intl.NumberFormat(undefined, {
      style: "currency",
      currency,
      maximumFractionDigits: amount % 1 === 0 ? 0 : 2,
    }).format(amount);
  } catch {
    return `${amount.toLocaleString()} ${currency}`;
  }
}

/* A marker swapped for the real number at render. The feature lists are
   static prose and the credit figure is not — it is whatever the server
   grants today, and writing it down is how the landing page came to promise
   twenty applications on a plan that buys six. */
const CREDITS_LINE = "__CREDITS__";

const PLANS = [
  {
    name: "Free",
    tier: "free",
    cadence: "forever",
    features: ["Job feed for your market", "AI fit scoring", "Ghost-listing detection", "Daily digest"],
    cta: "Start free",
    featured: false,
  },
  {
    name: "Pro",
    tier: "pro",
    cadence: "/ month",
    features: [
      "Everything in Free",
      "Mock interview simulator",
      "Negotiation coach",
      // Replaced at render with the real figure: these said 20 and 65 while
      // the live plans granted 100 and 500 credits, which is 6 and 33.
      CREDITS_LINE,
      "Priority digest placement",
    ],
    cta: "Go Pro",
    featured: true,
  },
  {
    name: "Elite",
    tier: "elite",
    cadence: "/ month",
    features: [
      "Everything in Pro",
      "Apply to as many jobs as your available credits allow.",
      "Hiring-manager lookup and direct messages",
      CREDITS_LINE,
    ],
    cta: "Go Elite",
    featured: false,
  },
];

export function Pricing() {
  const { user } = useAuth();
  const plans = usePrices();
  const { data: costs } = useQuery({
    queryKey: ["billing", "credit-costs"],
    queryFn: billingApi.creditCosts,
    retry: false,
  });

  const priceFor = (tier: string): string => {
    const plan = plans?.find((p) => p.tier === tier);
    // "Free" is already the card's title; repeating it as the price read as
    // a duplication rather than as a number.
    if (tier === "free") return plan ? formatPrice(plan.price, plan.currency) : "$0";
    // Never guess at a number someone will be charged.
    return plan ? formatPrice(plan.price, plan.currency) : "—";
  };

  /* The applications figure, from the same two numbers the server already
     sends. It was prose — "about 20 applications a month" — on a card whose
     own header read "100 credits / month", so each card contradicted itself
     by six applications to twenty. */
  const applicationsFor = (tier: string): string => {
    const credits = plans?.find((p) => p.tier === tier)?.credits;
    const cost = costs?.concierge;
    if (typeof credits !== "number" || !cost) return "Credits to apply with each month";
    const n = Math.floor(credits / cost);
    const plan = plans?.find((p) => p.tier === tier);
    const per = plan && !plan.renews ? `every ${plan.pass_days} days` : "a month";
    return n === 0
      ? "Credits for unlocking listings"
      : `Enough credits for about ${n} application${n === 1 ? "" : "s"} ${per}`;
  };

  /* Said on the pricing table, not only in the wallet after the fact. A
     credit allowance that lapses is a term of the sale, and a term nobody
     meets until they have paid is the kind that gets disputed. */
  const validityNote = (): string | null => {
    const days = costs?.validity_days ?? 0;
    const large = costs?.validity_days_large ?? days;
    if (days <= 0) return null;
    return large > days
      ? `Credits last ${days} days, or ${large} on the larger top-up packs. Buying more extends the whole balance.`
      : `Credits last ${days} days from the day you get them. Buying more extends the whole balance.`;
  };

  /* "a month" beside something that does not renew is a promise broken
     thirty days later, by which time nobody remembers being told. */
  const periodFor = (tier: string, fallback: string): string => {
    const plan = plans?.find((p) => p.tier === tier);
    if (!plan || plan.renews || tier === "free") return fallback;
    return `/ ${plan.pass_days} days`;
  };

  const creditsFor = (tier: string): string => {
    const plan = plans?.find((p) => p.tier === tier);
    // Guarded rather than assumed. During a deploy the browser can hold a
    // newer bundle than the API is serving, and reading a field that is not
    // there yet took the whole landing page down — a blank marketing site
    // for the length of a rollout is a worse bug than a missing line.
    const credits = plan?.credits;
    if (typeof credits !== "number") return "";
    if (tier === "free") return `${credits} credits to start`;
    return `${credits.toLocaleString()} credits ${plan?.renews === false ? `/ ${plan.pass_days} days` : "/ month"}`;
  };

  return (
    <section id="pricing" className="relative isolate overflow-hidden py-28 lg:py-36">
      <div aria-hidden className="pointer-events-none absolute inset-0 -z-10">
        <div className="absolute left-1/2 top-0 h-[32rem] w-[52rem] -translate-x-1/2 rounded-full bg-violet-soft/70 blur-[130px]" />
      </div>
      <div className="shell">
      <Reveal className="mx-auto max-w-3xl text-center">
        <span className="eyebrow t-eyebrow-lg">Pricing</span>
        <h2 className="t-h2 mt-4">Pay for reach, not for looking</h2>
        <p className="t-lead mt-5 text-ink-muted">
         Take control of your job search with flexible, affordable plans. Use your credits to find matching jobs, tailor your CV, apply automatically, and connect with recruiters. Choose the plan that fits your goals and scale up when you're ready for more opportunities.
        </p>
      </Reveal>

      <div className="mx-auto mt-16 grid max-w-6xl gap-6 lg:grid-cols-3 lg:gap-7">
        {PLANS.map((plan, i) => (
          <Reveal key={plan.name} delay={i as 0 | 1 | 2}>
            <Card
              className={cn(
                "flex h-full flex-col",
                "transition-all duration-300 hover:-translate-y-1",
                plan.featured
                  // The plan we want chosen is raised off the row rather
                  // than merely outlined — an outline is easy to miss at a
                  // glance, and this is the glance that decides.
                  ? "ring-gradient relative scale-[1.03] border-violet/60 bg-white lift-lg"
                  : "glass-light lift",
              )}
            >
              <CardHeader>
                {plan.featured && (
                  <span className="eyebrow mb-2 inline-block w-fit rounded-full bg-violet-soft px-2.5 py-1">
                    Most popular
                  </span>
                )}
                <CardTitle className="t-h3">{plan.name}</CardTitle>
                <div className="mt-2 flex items-baseline gap-1">
                  <span className="text-[clamp(2.4rem,3vw,3.4rem)] font-bold leading-none text-ink">{priceFor(plan.tier)}</span>
                  <span className="text-sm text-ink-muted">
                    {periodFor(plan.tier, plan.cadence)}
                  </span>
                </div>
                <p className="mt-1 text-xs font-semibold uppercase tracking-widest text-ink-faint">
                  {creditsFor(plan.tier)}
                </p>
              </CardHeader>
              <CardContent className="flex-1">
                <ul className="space-y-3">
                  {plan.features.map((feature) => (
                    <li key={feature} className="flex items-start gap-2.5 text-[0.98rem] leading-relaxed text-ink-muted">
                      <Check className="mt-0.5 h-4 w-4 shrink-0 text-good" strokeWidth={2} />
                      {feature === CREDITS_LINE ? applicationsFor(plan.tier) : feature}
                    </li>
                  ))}
                </ul>
              </CardContent>
              <CardFooter>
                <Button asChild variant={plan.featured ? "solid" : "outline"} className="w-full">
                  {/* Signed in, these all sent people to the sign-up page,
                      which is the one thing they had already done. The plans
                      they can actually buy are on the profile. */}
                  <Link to={user ? "/app/profile" : "/register"}>{plan.cta}</Link>
                </Button>
              </CardFooter>
            </Card>
          </Reveal>
        ))}
      </div>
      {validityNote() && (
        <p className="shell mt-8 text-center text-sm text-ink-muted">{validityNote()}</p>
      )}
      </div>
    </section>
  );
}
