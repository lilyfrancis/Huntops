import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { captureAttribution } from "./lib/attribution";
import { recordVisit } from "./lib/visits";
import "./index.css";

/* Before the first render, and once rather than per route change: a campaign
 * is only ever in the URL of the page the visitor landed on. Outside the
 * component tree so StrictMode's double mount cannot run it twice. */
captureAttribution();

/* After the capture, so the visit is recorded under the campaign that
 * brought it rather than under nothing. */
recordVisit();

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>
);
