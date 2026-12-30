import { useState } from "react";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";
import { Link, useNavigate } from "react-router-dom";
import { toast } from "sonner";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, ArrowRight } from "lucide-react";
import { AuthLayout } from "@/components/layout/auth-layout";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { ChipGroup, humanize } from "@/components/ui/chip-group";
import { TagInput } from "@/components/ui/tag-input";
import { useAuth } from "@/hooks/use-auth";
import { api } from "@/lib/api-client";
import { ApiError } from "@/lib/api-client";
import { wanted as landingWanted } from "@/lib/landing-journey";
import { clearAttribution, readAttribution } from "@/lib/attribution";
import { trackRegistration } from "@/lib/analytics";
import { homePathForRole } from "@/lib/routes";
import type { JobLane, JobType, PreferenceOptions, WorkMode } from "@/lib/types";

const schema = z
  .object({
    full_name: z.string().min(2, "Enter your name"),
    email: z.string().email("Enter a valid email"),
    password: z
      .string()
      .min(8, "At least 8 characters")
      .regex(/[A-Z]/, "Needs an uppercase letter")
      .regex(/[a-z]/, "Needs a lowercase letter")
      .regex(/[0-9]/, "Needs a number"),
    role: z.enum(["job_seeker", "employer"]),
    company_name: z.string().optional(),
    // Optional, not defaulted: a zod default makes the schema's input and
    // output types differ, which the form resolver cannot reconcile. The
    // submit handler reads it as false when absent, which is the same rule
    // — an unanswered question is a no.
    marketing_opt_in: z.boolean().optional(),
  })
  .refine((data) => data.role !== "employer" || !!data.company_name?.trim(), {
    message: "Company name is required for employers",
    path: ["company_name"],
  });
type FormValues = z.infer<typeof schema>;

const JOB_TYPE_LABEL: Record<JobType, string> = {
  full_time: "Full-time",
  part_time: "Part-time",
  contract: "Contract",
  internship: "Internship",
};

const WORK_MODE_LABEL: Record<WorkMode, string> = {
  remote: "Fully remote",
  hybrid: "Hybrid",
  onsite: "On site",
};

export function RegisterPage() {
  const { register: registerUser } = useAuth();
  const navigate = useNavigate();
  const [serverError, setServerError] = useState<string | null>(null);
  const [step, setStep] = useState<"account" | "hunt">("account");

  /* Asked first, and asked at signup rather than later, because it is the
     only preference that decides whether a listing is applicable at all. A
     feed full of US-only roles on day one reads as the matching being broken,
     and there is no second chance at a first impression. */
  const [eligibility, setEligibility] = useState<string[]>([]);
  const [workModes, setWorkModes] = useState<string[]>([]);
  const [markets, setMarkets] = useState<string[]>([]);
  const [locations, setLocations] = useState<string[]>([]);
  const [lanes, setLanes] = useState<string[]>([]);
  const [jobTypes, setJobTypes] = useState<string[]>([]);

  /* Public: the picker has to be populated before anyone has an account, and
     the endpoint only ever returns the operator's list of live markets. */
  const { data: options } = useQuery({
    queryKey: ["preference-options", "public"],
    queryFn: () => api.get<PreferenceOptions>("/api/users/preferences/options", { skipAuth: true }),
    retry: false,
  });

  const {
    register,
    handleSubmit,
    watch,
    setValue,
    trigger,
    formState: { errors, isSubmitting },
  } = useForm<FormValues>({
    resolver: zodResolver(schema),
    defaultValues: { role: "job_seeker" },
  });

  const role = watch("role");

  const onSubmit = async (values: FormValues) => {
    setServerError(null);
    try {
      const user = await registerUser({
        email: values.email,
        password: values.password,
        full_name: values.full_name,
        role: values.role,
        company_name: values.role === "employer" ? values.company_name : undefined,
        marketing_opt_in: values.marketing_opt_in ?? false,
        // Read at submit rather than on mount: a visitor can land on this
        // page with the campaign in its own URL, which mount order would
        // race.
        attribution: readAttribution(),
        preferences:
          values.role === "job_seeker"
            ? {
                // Both of these were collected on the form and then dropped
                // here. Eligibility above all: it is asked first precisely
                // because it decides whether a listing is applicable at all,
                // so losing it meant every new account started on the feed
                // it was asked the question to avoid.
                eligibility,
                work_modes: workModes as WorkMode[],
                target_markets: markets,
                locations,
                lanes: lanes as JobLane[],
                job_types: jobTypes as JobType[],
              }
            : undefined,
      });
      // After the account exists, not when the form is submitted: a failed
      // registration counted as a conversion teaches the ad platform to
      // find more people who cannot sign up.
      trackRegistration();
      // The account carries the answer now. Left behind, it would attribute
      // the next account made on this browser to the same ad.
      clearAttribution();
      toast.success("Welcome to JobQuick AI");
      // Ad traffic arrives at signup carrying the job it came for. Dropping
      // them on a generic feed after they clicked one specific role is how a
      // paid click turns into a bounce.
      // Someone who arrived from the remote-jobs page picked specific
      // roles before they had an account. They go to those, not to a feed
      // of matches we have nothing yet to match on.
      const picked = landingWanted();
      if (picked && user.role === "job_seeker") {
        navigate("/app/your-jobs", { replace: true });
        return;
      }

      const wanted = new URLSearchParams(window.location.search).get("job");
      navigate(
        wanted && user.role === "job_seeker"
          ? `/app?job=${encodeURIComponent(wanted)}`
          : homePathForRole(user.role),
        { replace: true },
      );
    } catch (e) {
      setServerError(e instanceof ApiError ? e.message : "Something went wrong");
      setStep("account");
      toast.error("Registration failed");
    }
  };

  /* Employers have no feed to shape, so they submit straight from step one. */
  const goToHuntStep = async () => {
    if (await trigger()) setStep("hunt");
  };

  if (step === "hunt") {
    return (
      <AuthLayout>
        <button
          type="button"
          onClick={() => setStep("account")}
          className="mb-4 inline-flex items-center gap-1.5 text-sm font-medium text-ink-muted transition-colors hover:text-ink"
        >
          <ArrowLeft className="h-3.5 w-3.5" /> Back
        </button>

        <h2 className="mb-1 text-xl text-ink">What should we hunt for?</h2>
        <p className="mb-6 text-sm text-ink-muted">
          This shapes your feed from day one. You can change any of it later.
        </p>

        <div className="space-y-6">
          <div className="space-y-2">
            <Label>Where can you legally work?</Label>
            <ChipGroup
              aria-label="Where you can apply from"
              options={(options?.eligibility ?? []).map((place) => ({ value: place, label: place }))}
              value={eligibility}
              onChange={setEligibility}
            />
            <p className="text-xs text-ink-faint">
              Not where the job is — where you are allowed to apply from. Pick Nigeria and
              you'll get remote roles anywhere that accept Nigerians, plus roles in Nigeria.
              Pick more than one if you hold more than one right to work.
            </p>
          </div>

          <div className="space-y-2">
            <Label>How do you want to work?</Label>
            <ChipGroup
              aria-label="Work mode"
              options={(options?.work_modes ?? []).map((m) => ({
                value: m,
                label: WORK_MODE_LABEL[m] ?? humanize(m),
              }))}
              value={workModes}
              onChange={setWorkModes}
            />
          </div>

          <div className="space-y-2">
            <Label>Any of our markets in particular? (optional)</Label>
            <ChipGroup
              aria-label="Target markets"
              options={(options?.markets ?? []).map((m) => ({ value: m, label: m }))}
              value={markets}
              onChange={setMarkets}
              emptyHint="No markets are live yet — you'll see every job we have until one is."
            />
          </div>

          <div className="space-y-2">
            <Label>Any particular city? (optional)</Label>
            <TagInput
              aria-label="Cities"
              value={locations}
              onChange={setLocations}
              placeholder="Type a city and press Enter"
            />
            <p className="text-xs text-ink-faint">
              Remote roles in your market always show, whatever you put here.
            </p>
          </div>

          <div className="space-y-2">
            <Label>What kind of work?</Label>
            <ChipGroup
              aria-label="Job families"
              options={(options?.lanes ?? []).map((l) => ({ value: l, label: humanize(l) }))}
              value={lanes}
              onChange={setLanes}
            />
          </div>

          <div className="space-y-2">
            <Label>Employment type</Label>
            <ChipGroup
              aria-label="Employment types"
              options={(options?.job_types ?? []).map((t) => ({
                value: t,
                label: JOB_TYPE_LABEL[t] ?? humanize(t),
              }))}
              value={jobTypes}
              onChange={setJobTypes}
            />
          </div>

          {/* Unticked, and it stays unticked. A pre-ticked box is not consent
            under the NDPR or the GDPR, so a list built on one cannot be
            used — and the whole point of asking is to have a list that can.
            Named plainly, because "updates" is not what the emails are. */}
        <label className="flex cursor-pointer items-start gap-2.5 text-sm text-ink-muted">
          <input
            type="checkbox"
            {...register("marketing_opt_in")}
            className="mt-0.5 h-4 w-4 shrink-0 rounded border-border-strong accent-violet"
          />
          <span>Email me job-search tips and JobQuick offers.</span>
        </label>

        {serverError && <p className="text-sm text-danger">{serverError}</p>}

          <Button onClick={handleSubmit(onSubmit)} className="w-full" disabled={isSubmitting}>
            {isSubmitting ? "Creating account…" : "Create account"}
          </Button>
          <p className="text-center text-xs text-ink-faint">
            Skip anything you're unsure about — an empty choice means "show me everything".
          </p>
        </div>
      </AuthLayout>
    );
  }

  return (
    <AuthLayout>
      <h2 className="mb-1 text-xl text-ink">Create your account</h2>
      <p className="mb-6 text-sm text-ink-muted">Free to start — upgrade when it's working for you.</p>

      <Tabs value={role} onValueChange={(v) => setValue("role", v as FormValues["role"])} className="mb-5">
        <TabsList className="w-full">
          <TabsTrigger value="job_seeker" className="flex-1">
            Job seeker
          </TabsTrigger>
          <TabsTrigger value="employer" className="flex-1">
            Employer
          </TabsTrigger>
        </TabsList>
      </Tabs>

      <form onSubmit={handleSubmit(onSubmit)} className="space-y-4">
        <div className="space-y-1.5">
          <Label htmlFor="full_name">Full name</Label>
          <Input id="full_name" autoComplete="name" {...register("full_name")} />
          {errors.full_name && <p className="text-xs text-danger">{errors.full_name.message}</p>}
        </div>

        {role === "employer" && (
          <div className="space-y-1.5">
            <Label htmlFor="company_name">Company name</Label>
            <Input id="company_name" {...register("company_name")} />
            {errors.company_name && <p className="text-xs text-danger">{errors.company_name.message}</p>}
          </div>
        )}

        <div className="space-y-1.5">
          <Label htmlFor="email">Email</Label>
          <Input id="email" type="email" autoComplete="email" {...register("email")} />
          {errors.email && <p className="text-xs text-danger">{errors.email.message}</p>}
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="password">Password</Label>
          <Input id="password" type="password" autoComplete="new-password" {...register("password")} />
          {errors.password && <p className="text-xs text-danger">{errors.password.message}</p>}
        </div>

        {/* Unticked, and it stays unticked. A pre-ticked box is not consent
            under the NDPR or the GDPR, so a list built on one cannot be
            used — and the whole point of asking is to have a list that can.
            Named plainly, because "updates" is not what the emails are. */}
        <label className="flex cursor-pointer items-start gap-2.5 text-sm text-ink-muted">
          <input
            type="checkbox"
            {...register("marketing_opt_in")}
            className="mt-0.5 h-4 w-4 shrink-0 rounded border-border-strong accent-violet"
          />
          <span>Email me job-search tips and JobQuick offers.</span>
        </label>

        {serverError && <p className="text-sm text-danger">{serverError}</p>}

        {role === "job_seeker" ? (
          <Button type="button" onClick={goToHuntStep} className="w-full">
            Continue <ArrowRight className="h-4 w-4" />
          </Button>
        ) : (
          <Button type="submit" className="w-full" disabled={isSubmitting}>
            {isSubmitting ? "Creating account…" : "Create account"}
          </Button>
        )}
      </form>

      <p className="mt-6 text-sm text-ink-muted">
        Already have an account?{" "}
        <Link to="/login" className="text-accent-strong hover:underline">
          Sign in
        </Link>
      </p>
    </AuthLayout>
  );
}
