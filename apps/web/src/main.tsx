import { StrictMode, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";

import { DeltaPage } from "./pages/DeltaPage";
import { AskPage } from "./pages/AskPage";
import { PathPage } from "./pages/PathPage";
import { ProfilePage } from "./pages/ProfilePage";
import { ScreenPage } from "./pages/ScreenPage";
import { WatchTargetsPage } from "./pages/WatchTargetsPage";
import { Workspace } from "./workspace/Workspace";
import { Navigation } from "./shell/Navigation";
import { Research } from "./workbench/Research";
import { CompanyBrain } from "./workbench/CompanyBrain";
import { Queries } from "./workbench/Queries";
import { Evaluations, DataHealth } from "./workbench/Evaluations";
import { SourceSettings } from "./workbench/SourcePolicies";
import "./styles.css";
import "./design.css";

interface QueryInput {
  readonly view: string | null;
  readonly entityRef: string | null;
  readonly asOf: string | null;
  readonly from: string | null;
  readonly to: string | null;
  readonly temporalView: "world" | "belief" | null;
}

function getQueryInput(): QueryInput {
  const query = new URLSearchParams(window.location.search);
  const temporalView = query.get("temporal_view");
  const pathParts = window.location.pathname.split("/").filter(Boolean);
  const route = pathParts[0];
  const entityRef =
    route === "profile" ? (pathParts[1] ?? null) : query.get("entity_ref");
  return {
    view: route === "path" ? "path" : query.get("view"),
    entityRef,
    asOf: query.get("as_of"),
    from: query.get("from"),
    to: query.get("to"),
    temporalView:
      temporalView === "world" || temporalView === "belief"
        ? temporalView
        : null,
  };
}

function App() {
  const [query, setQuery] = useState<QueryInput>(getQueryInput);

  useEffect(() => {
    const synchronizeQuery = () => setQuery(getQueryInput());
    window.addEventListener("popstate", synchronizeQuery);
    return () => window.removeEventListener("popstate", synchronizeQuery);
  }, []);

  if (location.pathname === "/settings/sources") return <SourceSettings />;
  if (location.pathname === "/queries") return <Queries />;
  if (location.pathname === "/research") return <Research />;
  if (location.pathname === "/brain") return <CompanyBrain />;
  if (location.pathname === "/evaluations") return <Evaluations />;
  if (location.pathname === "/data-health") return <DataHealth />;
  return window.location.pathname === "/" && !query.view && !query.entityRef ? (
    <Workspace />
  ) : window.location.pathname === "/watch-targets" ? (
    <WatchTargetsPage />
  ) : window.location.pathname === "/ask" ? (
    <AskPage />
  ) : window.location.pathname === "/screen" ? (
    <ScreenPage />
  ) : query.view === "path" ? (
    <PathPage
      sourceEntityRef={window.location.pathname.split("/")[2] ?? null}
      targetEntityRef={window.location.pathname.split("/")[3] ?? null}
      asOf={query.asOf ?? new Date().toISOString()}
    />
  ) : query.view === "delta" ? (
    <DeltaPage
      entityRef={query.entityRef}
      from={query.from}
      to={query.to}
      temporalView={query.temporalView}
    />
  ) : (
    <ProfilePage entityRef={query.entityRef} asOf={query.asOf} />
  );
}

const root = document.getElementById("root");
if (root === null) {
  throw new Error("Application root is missing");
}
createRoot(root).render(
  <StrictMode>
    <div className="app-shell">
      <Navigation />
      <div className="app-main">
        <App />
      </div>
    </div>
  </StrictMode>,
);
