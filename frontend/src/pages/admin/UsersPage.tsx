import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { BadgeCheck, FlaskConical, ShieldBan, ShieldCheck, Users as UsersIcon } from "lucide-react";
import { PageHeader } from "@/components/layout/page-header";
import { Card } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ApiError } from "@/lib/api-client";
import { PageSpinner } from "@/components/ui/spinner";
import { EmptyState } from "@/components/ui/empty-state";
import { adminApi } from "@/lib/api";
import { humanize } from "@/lib/labels";

/** "pack:starter" and "pro_pass" are storage keys, not something to show. */
function packLabel(item: string): string {
  if (item === "unrecorded") return "before this was recorded";
  return humanize(item.replace(/^pack:/, "").replace(/_/g, " "));
}

export function UsersPage() {
  const queryClient = useQueryClient();
  /* Four slices of the same list rather than four pages. "Paid" and
     "Free plan" are deliberately different questions: someone whose 30-day
     pass lapsed is back on the free tier and is still a customer, and a
     filter that only knew about tiers would file them with people who have
     never paid anything. */
  const [filter, setFilter] = useState<"all" | "paid" | "unpaid" | "free" | "pro" | "elite">("all");
  const [sort, setSort] = useState<"newest" | "spend" | "credits" | "name">("newest");
  const [search, setSearch] = useState("");
  const [days, setDays] = useState<number | undefined>(undefined);
  /* Which date the period means. "Joined" with Have paid is how many of
     last week's signups bought anything, which is what an ad is judged on.
     "Bought" is who paid that week whenever they arrived, which is who to
     thank or chase. Shown as a choice rather than picked silently: a list
     answering the other question looks like missing customers. */
  const [datedBy, setDatedBy] = useState<"joined" | "bought">("joined");

  const query = (() => {
    if (filter === "paid") return { paid: true };
    if (filter === "unpaid") return { paid: false };
    if (filter === "all") return {};
    return { plan: filter };
  })();

  const { data: users, isLoading } = useQuery({
    queryKey: ["admin", "users", filter, sort, search, days ?? "all", datedBy],
    queryFn: () =>
      adminApi.users({ ...query, sort, q: search || undefined, days, dated_by: datedBy }),
  });

  const approveMutation = useMutation({
    mutationFn: (id: string) => adminApi.approveUser(id),
    onSuccess: () => {
      toast.success("User approved");
      queryClient.invalidateQueries({ queryKey: ["admin", "users"] });
    },
  });
  const suspendMutation = useMutation({
    mutationFn: (id: string) => adminApi.suspendUser(id),
    onSuccess: () => {
      toast.success("User suspended");
      queryClient.invalidateQueries({ queryKey: ["admin", "users"] });
    },
  });

  /* Also refreshes analytics: the signup counts read this flag, so leaving
     a stale copy on screen would show a number that no longer matches the
     exclusion the admin just made. */
  /* Asked for rather than generated, because it is what ties the account
     change back to a real transaction — and what stops a retried webhook
     paying out a second time. */
  const grantMutation = useMutation({
    mutationFn: ({ id, tier, reference, amount }: {
      id: string; tier: string; reference: string; amount?: number;
    }) => adminApi.grantPlan(id, { tier, reference, amount, currency: "NGN" }),
    onSuccess: (user) => {
      toast.success(`${user.email} is on ${humanize(user.subscription_tier)}`);
      queryClient.invalidateQueries({ queryKey: ["admin", "users"] });
      queryClient.invalidateQueries({ queryKey: ["admin", "purchases"] });
    },
    onError: (e) => toast.error(e instanceof ApiError ? e.message : "Couldn't record that"),
  });

  function recordPayment(id: string, email: string) {
    const tier = window.prompt(`Which plan did ${email} pay for? Type pro or elite.`, "pro");
    if (!tier) return;
    const reference = window.prompt(
      "Paystack transaction reference. Find it on the transaction in your Paystack dashboard — " +
        "it keys the grant, so a webhook arriving later cannot pay out twice.",
    );
    if (!reference) return;
    const naira = window.prompt("Amount paid, in naira. Leave blank if you are not sure.", "7500");
    const amount = naira && Number(naira) > 0 ? Math.round(Number(naira) * 100) : undefined;
    grantMutation.mutate({ id, tier: tier.trim().toLowerCase(), reference: reference.trim(), amount });
  }

  const testMutation = useMutation({
    mutationFn: ({ id, isTest }: { id: string; isTest: boolean }) => adminApi.setTestAccount(id, isTest),
    onSuccess: (_data, { isTest }) => {
      toast.success(isTest ? "Marked as a test account" : "Counted as a real signup");
      queryClient.invalidateQueries({ queryKey: ["admin", "users"] });
      queryClient.invalidateQueries({ queryKey: ["admin", "analytics"] });
    },
  });

  return (
    <div>
      <PageHeader eyebrow="Accounts" title="Users" />

      <div className="mb-4 flex flex-wrap items-center gap-2">
        {([
          ["all", "Everyone"],
          ["paid", "Have paid"],
          ["unpaid", "Never paid"],
          ["free", "On free"],
          ["pro", "On Pro"],
          ["elite", "On Elite"],
        ] as const).map(([value, label]) => (
          <Button
            key={value}
            size="sm"
            variant={filter === value ? "solid" : "outline"}
            onClick={() => setFilter(value)}
          >
            {label}
          </Button>
        ))}

        <span className="mx-1 h-4 w-px bg-line" aria-hidden />

        {([
          [undefined, "Any time"],
          [1, "Today"],
          [7, "7 days"],
          [30, "30 days"],
        ] as const).map(([value, label]) => (
          <Button
            key={label}
            size="sm"
            variant={days === value ? "solid" : "outline"}
            onClick={() => setDays(value)}
          >
            {label}
          </Button>
        ))}

        {days !== undefined && (
          <select
            className="rounded-md border border-line bg-surface px-2 py-1.5 text-sm text-ink"
            value={datedBy}
            onChange={(e) => setDatedBy(e.target.value as typeof datedBy)}
          >
            <option value="joined">who joined then</option>
            <option value="bought">who bought then</option>
          </select>
        )}

        <select
          className="ml-auto rounded-md border border-line bg-surface px-2 py-1.5 text-sm text-ink"
          value={sort}
          onChange={(e) => setSort(e.target.value as typeof sort)}
        >
          <option value="newest">Newest first</option>
          <option value="spend">Biggest spend</option>
          <option value="credits">Most credits</option>
          <option value="name">Name</option>
        </select>

        <input
          className="rounded-md border border-line bg-surface px-2 py-1.5 text-sm text-ink"
          placeholder="Search name or email"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
      </div>

      {sort === "spend" && (
        /* Spend lives in the ledger rather than on the user, so it orders
           the page it fetched, not the whole table. Said out loud, because
           a sort that quietly means something narrower than its label is a
           trap. */
        <p className="mb-3 text-xs text-ink-muted">
          Sorted within this page of results.
        </p>
      )}

      {isLoading ? (
        <PageSpinner />
      ) : !users || users.length === 0 ? (
        <EmptyState
          icon={UsersIcon}
          title={
            filter === "all" && days === undefined && !search
              ? "No users yet"
              : "Nobody matches these filters"
          }
        />
      ) : (
        <div className="space-y-2">
          {users.map((u) => (
            <Card key={u.id} className="flex items-center justify-between gap-4 p-3.5">
              <div className="min-w-0">
                <p className="truncate text-sm font-medium text-ink">{u.full_name}</p>
                <p className="truncate text-xs text-ink-muted">{u.email}</p>
                {u.purchases > 0 && (
                  <p className="truncate text-xs text-good">
                    {u.spend ?? `${u.purchases} purchase${u.purchases === 1 ? "" : "s"}`}
                    {u.last_item ? ` · last: ${packLabel(u.last_item)}` : ""}
                  </p>
                )}
              </div>
              <div className="flex shrink-0 items-center gap-2">
                <Badge tone={u.subscription_tier === "free" ? "neutral" : "good"}>
                  {humanize(u.subscription_tier)}
                </Badge>
                <Badge tone="neutral">{humanize(u.role)}</Badge>
                {!u.is_approved && <Badge tone="warning">Pending</Badge>}
                {u.is_test && <Badge tone="neutral">Test</Badge>}
                <Button
                  size="sm"
                  variant="ghost"
                  title={u.is_test ? "Count this account in signups" : "Leave this account out of signups"}
                  onClick={() => testMutation.mutate({ id: u.id, isTest: !u.is_test })}
                >
                  <FlaskConical className={`h-3.5 w-3.5 ${u.is_test ? "text-ink" : "text-ink-muted"}`} />
                </Button>
                {!u.is_approved && (
                  <Button size="sm" variant="outline" onClick={() => approveMutation.mutate(u.id)}>
                    <ShieldCheck className="h-3.5 w-3.5" /> Approve
                  </Button>
                )}
                <Button
                  size="sm"
                  variant="outline"
                  title="They paid but the webhook never arrived — give them the plan"
                  onClick={() => recordPayment(u.id, u.email)}
                >
                  <BadgeCheck className="h-3.5 w-3.5" /> Record payment
                </Button>
                <Button size="sm" variant="ghost" onClick={() => suspendMutation.mutate(u.id)}>
                  <ShieldBan className="h-3.5 w-3.5 text-danger" />
                </Button>
              </div>
            </Card>
          ))}
        </div>
      )}
    </div>
  );
}
