import { Navigate, Outlet, useLocation } from "react-router-dom";
import { useAuth } from "@/hooks/use-auth";
import { PageSpinner } from "@/components/ui/spinner";
import type { UserRole } from "@/lib/types";
import { homePathForRole } from "@/lib/routes";
import { isLandingVisitor } from "@/lib/landing-journey";

/** Reading it clears it, so this redirect happens once and not again. */
const LANDING_SCREEN = "/app/your-jobs";

export function ProtectedRoute({ roles }: { roles?: UserRole[] }) {
  const { user, isLoading } = useAuth();
  const location = useLocation();

  if (isLoading) return <PageSpinner />;

  if (!user) {
    return <Navigate to="/login" state={{ from: location.pathname }} replace />;
  }

  if (roles && !roles.includes(user.role)) {
    return <Navigate to={homePathForRole(user.role)} replace />;
  }

  // Someone who came from the remote-jobs page goes to what they picked,
  // however they got signed in. Doing this at signup alone missed the two
  // commoner cases by far: logging in with an account they already had,
  // and arriving already signed in — which is most people who click an
  // advert on a phone they use every day.
  if (
    user.role === "job_seeker" &&
    location.pathname !== LANDING_SCREEN &&
    isLandingVisitor()
  ) {
    return <Navigate to={LANDING_SCREEN} replace />;
  }

  return <Outlet />;
}
