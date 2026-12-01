// 路由壳（react-router-dom）：8 个路由与原 Next App Router 文件路由一一对应
// （/ 问答主页 · /login · /console · /eval · /dashboard · /graph · /system · catch-all 404）。
// 页面组件原样保留在 src/app/*/page.tsx，仅外层从文件路由换成显式路由表。

import { Route, Routes } from "react-router-dom";
import Home from "@/app/page";
import LoginPage from "@/app/login/page";
import ConsolePage from "@/app/console/page";
import DashboardPage from "@/app/dashboard/page";
import EvalPage from "@/app/eval/page";
import GraphPage from "@/app/graph/page";
import SystemSettingsPage from "@/app/system/page";
import IngestPage from "@/app/system/ingest/page";
import IngestAuditPage from "@/app/system/ingest/audit/page";

// 404 兜底页：大号渐变 404 + 提示语，居中
function NotFound() {
  return (
    <main className="flex min-h-dvh flex-1 flex-col items-center justify-center gap-3 bg-canvas p-8 text-center">
      <p className="text-grad text-7xl font-semibold tracking-tight">404</p>
      <p className="text-sm text-dim">This page could not be found.</p>
      <a
        href="/"
        className="mt-2 rounded-xl border border-line px-4 py-2 text-xs font-medium text-dim transition hover:border-accent/40 hover:bg-accent-soft hover:text-accent"
      >
        ← Home
      </a>
    </main>
  );
}

export default function App() {
  return (
    <Routes>
      <Route path="/" element={<Home />} />
      <Route path="/login" element={<LoginPage />} />
      <Route path="/console" element={<ConsolePage />} />
      <Route path="/dashboard" element={<DashboardPage />} />
      <Route path="/graph" element={<GraphPage />} />
      <Route path="/eval" element={<EvalPage />} />
      <Route path="/system" element={<SystemSettingsPage />} />
      <Route path="/system/ingest" element={<IngestPage />} />
      <Route path="/system/ingest/audit" element={<IngestAuditPage />} />
      <Route path="*" element={<NotFound />} />
    </Routes>
  );
}
