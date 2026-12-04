// en messages: dashboard（从 lib/i18n.tsx 按 feature 拆出）
export const enDashboard = {
  // Business dashboard (A16)
  dashboardTitle: "Dashboard",
  dashSub: "Live aggregation from the business DB (server caches 30s) · amounts in CNY",
  dashProjects: "Projects",
  dashAmountTotal: "Awarded total",
  dashAmountAvg: "Average award",
  unitYi: "100M CNY",
  unitWan: "10k CNY",
  unitYuan: "CNY",
  dashRegions: "Regions",
  dashSubjects: "Subject matters",
  dashSuppliers: "Winning suppliers",
  dashDaily: "Projects per publish day",
  dashRegionTop: "Top 10 regions (projects)",
  dashSubjectTop: "Top 10 subject matters (projects)",
  dashPurchaserTop: "Top 10 purchasers (awarded, 100M CNY)",
  dashSupplierTop: "Top 10 suppliers (awarded, 100M CNY)",
  dashAmountNote:
    "Note: one source record (a care-service project) reported 6.6bn CNY; corrected to 0.66m CNY by order of magnitude (estimated, not the source value).",
  dashFeedback: "Answer feedback",
  dashSends: "Chat sends",
  dashSendsNote: "Cumulative since this process started (reset on restart)",
  dashUnavailable: "Business DB unavailable — data section degraded (no zeros shown)",
  dashBack: "Back to chat",
};
