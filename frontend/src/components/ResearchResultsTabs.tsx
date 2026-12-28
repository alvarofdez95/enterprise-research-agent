import { useEffect, useState, type KeyboardEvent } from "react";

import type { ResearchResponse } from "../api/client";
import { AuditPanel } from "./AuditPanel";
import { GraphTopologyPanel } from "./GraphTopologyPanel";
import { PlanPanel } from "./PlanPanel";
import { ReportViewer } from "./ReportViewer";

type ResultTabId = "report" | "plan" | "audit" | "graph";

interface ResearchResultsTabsProps {
  result: ResearchResponse;
}

const TAB_ORDER: readonly ResultTabId[] = ["report", "plan", "audit", "graph"] as const;

export function ResearchResultsTabs({ result }: ResearchResultsTabsProps) {
  const [activeTab, setActiveTab] = useState<ResultTabId>("report");

  useEffect(() => {
    setActiveTab("report");
  }, [result.run_id]);

  const auditTrail = result.audit_trail ?? [];

  const tabs: ReadonlyArray<{ id: ResultTabId; label: string; count?: number }> = [
    { id: "report", label: "Report", count: result.evidence.length },
    { id: "plan", label: "Plan", count: result.plan.tools.length },
    { id: "audit", label: "Audit", count: auditTrail.length },
    { id: "graph", label: "Graph" },
  ];

  function handleTabKeyDown(event: KeyboardEvent<HTMLButtonElement>, currentIndex: number) {
    let nextIndex: number | null = null;
    if (event.key === "ArrowRight") {
      nextIndex = (currentIndex + 1) % TAB_ORDER.length;
    } else if (event.key === "ArrowLeft") {
      nextIndex = (currentIndex - 1 + TAB_ORDER.length) % TAB_ORDER.length;
    } else if (event.key === "Home") {
      nextIndex = 0;
    } else if (event.key === "End") {
      nextIndex = TAB_ORDER.length - 1;
    }
    if (nextIndex !== null) {
      event.preventDefault();
      const nextTab = TAB_ORDER[nextIndex];
      if (nextTab) {
        setActiveTab(nextTab);
      }
    }
  }

  return (
    <div data-testid="research-results-tabs" className="space-y-4">
      <div
        role="tablist"
        aria-label="Research output views"
        className="flex flex-wrap gap-1.5 rounded-xl border border-slate-200 bg-white p-1.5 shadow-sm"
      >
        {tabs.map((tab, idx) => {
          const selected = activeTab === tab.id;
          return (
            <button
              key={tab.id}
              id={`tab-${tab.id}`}
              type="button"
              role="tab"
              aria-selected={selected}
              aria-controls={`tabpanel-${tab.id}`}
              tabIndex={selected ? 0 : -1}
              onClick={() => setActiveTab(tab.id)}
              onKeyDown={(e) => handleTabKeyDown(e, idx)}
              className={`inline-flex items-center gap-2 rounded-lg px-3.5 py-2 text-sm font-semibold transition focus:outline-none focus:ring-2 focus:ring-indigo-500 ${
                selected
                  ? "bg-indigo-600 text-white shadow-sm"
                  : "text-slate-600 hover:bg-slate-100 hover:text-slate-900"
              }`}
            >
              <span>{tab.label}</span>
              {tab.count !== undefined && (
                <span
                  className={`rounded-full px-1.5 py-0.5 font-mono text-[11px] ${
                    selected ? "bg-indigo-500 text-white" : "bg-slate-100 text-slate-600"
                  }`}
                >
                  {tab.count}
                </span>
              )}
            </button>
          );
        })}
      </div>

      <div id={`tabpanel-${activeTab}`} role="tabpanel" aria-labelledby={`tab-${activeTab}`}>
        {activeTab === "report" && <ReportViewer result={result} />}
        {activeTab === "plan" && <PlanPanel plan={result.plan} auditTrail={auditTrail} />}
        {activeTab === "audit" && <AuditPanel result={result} />}
        {activeTab === "graph" && <GraphTopologyPanel auditTrail={auditTrail} />}
      </div>
    </div>
  );
}
