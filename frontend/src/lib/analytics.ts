/**
 * Ad-platform events, sent where they cannot break anything.
 *
 * The pixel is a third-party script on a page that still has to work when
 * it is absent — ad blockers remove it, corporate networks block the
 * domain, and it simply fails to load on a bad connection. So every call
 * here is a no-op when `fbq` is missing, and a throw inside it never
 * reaches the caller: a registration must not fail because a marketing tag
 * did.
 *
 * Nothing identifying is sent. Meta gets the event name and, for a
 * purchase, the amount — never an email, a name, or anything about the
 * jobs somebody looked at.
 */

type Fbq = (...args: unknown[]) => void;

declare global {
  interface Window {
    fbq?: Fbq;
  }
}

function send(kind: "track" | "trackCustom", event: string, params?: Record<string, unknown>) {
  try {
    window.fbq?.(kind, event, params);
  } catch {
    // Deliberately silent. There is nothing the user can do about it and
    // nothing the product should change because of it.
  }
}

/** Somebody finished signing up. */
export function trackRegistration() {
  send("track", "CompleteRegistration");
}

/**
 * Somebody sent their first application.
 *
 * Once per browser, which is what makes it worth optimising against: the
 * first application is the moment a signup becomes a user, and counting
 * every later one would let a handful of heavy users look like a crowd.
 * Kept in localStorage rather than asked of the server, because the server
 * does not need to know and this must not cost a request.
 */
const FIRST_APPLICATION_KEY = "jobquick:first-application-sent";

export function trackFirstApplication() {
  try {
    if (localStorage.getItem(FIRST_APPLICATION_KEY)) return;
    localStorage.setItem(FIRST_APPLICATION_KEY, "1");
  } catch {
    // Private browsing, or storage disabled. Send it anyway: a duplicate is
    // a smaller problem than never recording the event at all.
  }
  send("trackCustom", "FirstApplication");
}

/** Somebody paid. The amount is what the ad platform optimises against. */
export function trackPurchase(value: number, currency: string) {
  send("track", "Purchase", { value, currency });
}
