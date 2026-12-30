import { useEffect } from "react";
import { LandingNav } from "@/components/landing/landing-nav";
import { Hero } from "@/components/landing/hero";
import { JobMarquee } from "@/components/landing/job-marquee";
import { Features } from "@/components/landing/features";
import { HowItWorks } from "@/components/landing/how-it-works";
import { CreditsChart } from "@/components/landing/credits-chart";
import { Pricing } from "@/components/landing/pricing";
import { FinalCta } from "@/components/landing/final-cta";
import { LandingFooter } from "@/components/landing/landing-footer";

export function LandingPage() {
  // Arriving with #how, #features or #pricing should land on that section.
  // The sections are below lazily-loaded content, so the element does not
  // exist on the first paint and the browser's own hash scroll finds
  // nothing — which is why the page used to stay at the top. The menu on
  // /remote-jobs.html links here with exactly these hashes.
  //
  // Only on mount: scrolling the reader somewhere every time the hash
  // changes would fight them as they move around the page themselves.
  useEffect(() => {
    const id = window.location.hash.slice(1);
    if (!id) return;
    let tries = 0;
    const find = () => {
      const target = document.getElementById(id);
      if (target) {
        target.scrollIntoView({ behavior: "smooth", block: "start" });
      } else if (tries++ < 20) {
        // About a second in all, then give up quietly: a hash naming a
        // section that no longer exists is not worth an error.
        window.setTimeout(find, 50);
      }
    };
    const started = window.requestAnimationFrame(find);
    return () => window.cancelAnimationFrame(started);
  }, []);

  return (
    <div className="min-h-screen bg-bg">
      <LandingNav />
      <main>
        <Hero />
        <JobMarquee />
        <Features />
        <HowItWorks />
        <CreditsChart />
        <Pricing />
        <FinalCta />
      </main>
      <LandingFooter />
    </div>
  );
}
