import path from "path";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import { defineConfig } from "vite";

const apiTarget = process.env.VITE_API_BASE_URL ?? "http://localhost:8000";

/* The site's own address, baked into index.html at build time.
   Open Graph scrapers — WhatsApp, Facebook, Twitter — fetch the preview
   image from outside the browser, so a relative path resolves against
   nothing and the preview comes back blank. It has to be absolute. */
const siteUrl = (process.env.VITE_SITE_URL ?? "https://jobquick.site").replace(/\/$/, "");

/* The Meta pixel. Empty disables it, which is what a local or staging build
   wants: test traffic in the same dataset as real traffic makes the
   campaign numbers worse, not better. */
const metaPixelId = process.env.VITE_META_PIXEL_ID ?? "1995734998062430";

/* Substituted rather than Vite's own %VITE_X% syntax, which leaves the
   literal placeholder in the page when the variable is unset — an og:image
   reading "%VITE_SITE_URL%/..." is worse than one that is merely wrong. */
function htmlVars() {
  return {
    name: "html-vars",
    transformIndexHtml(html: string) {
      return html
        .replaceAll("__SITE_URL__", siteUrl)
        .replace(
          "__META_PIXEL_SNIPPET__",
          metaPixelId
            ? `<script>
!function(f,b,e,v,n,t,s){if(f.fbq)return;n=f.fbq=function(){n.callMethod?
n.callMethod.apply(n,arguments):n.queue.push(arguments)};if(!f._fbq)f._fbq=n;
n.push=n;n.loaded=!0;n.version='2.0';n.queue=[];t=b.createElement(e);t.async=!0;
t.src=v;s=b.getElementsByTagName(e)[0];s.parentNode.insertBefore(t,s)}(window,
document,'script','https://connect.facebook.net/en_US/fbevents.js');
fbq('init', '${metaPixelId}');
fbq('track', 'PageView');
</script>
<noscript><img height="1" width="1" style="display:none"
src="https://www.facebook.com/tr?id=${metaPixelId}&ev=PageView&noscript=1" /></noscript>`
            : "<!-- Meta pixel disabled: VITE_META_PIXEL_ID is empty -->",
        );
    },
  };
}

export default defineConfig({
  plugins: [react(), tailwindcss(), htmlVars()],
  resolve: {
    alias: {
      "@": path.resolve(import.meta.dirname, "./src"),
    },
  },
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: apiTarget,
        changeOrigin: true,
      },
      "/health": {
        target: apiTarget,
        changeOrigin: true,
      },
    },
  },
});
