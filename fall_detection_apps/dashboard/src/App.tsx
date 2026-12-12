import { Link, Route, Routes } from "react-router";
import { AppLayout } from "@/components/layout/AppLayout";
import { MonitoringPage } from "@/pages/MonitoringPage";
import { ElderPage } from "@/pages/ElderPage";
import { IncidentPage } from "@/pages/IncidentPage";
import { AnalyticsPage } from "@/pages/AnalyticsPage";
import { ReportsPage } from "@/pages/ReportsPage";
import { EmptyState } from "@/components/states";

export default function App() {
  return (
    <Routes>
      <Route element={<AppLayout />}>
        <Route index element={<MonitoringPage />} />
        <Route path="elders/:id" element={<ElderPage />} />
        <Route path="incidents/:id" element={<IncidentPage />} />
        <Route path="analytics" element={<AnalyticsPage />} />
        <Route path="reports" element={<ReportsPage />} />
        <Route
          path="*"
          element={
            <EmptyState title="This page doesn't exist.">
              <Link to="/" className="text-brand-ink underline">
                Back to Monitoring
              </Link>
            </EmptyState>
          }
        />
      </Route>
    </Routes>
  );
}
