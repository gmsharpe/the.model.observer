// Seeded Defect Fixture 05: Tailwind Purple Aurora + Eyebrow + Fake Pulse + Card Inception + Missing Img Alt
export function DashboardMetricsSlop() {
  return (
    <main className="bg-gradient-to-r from-indigo-500 via-purple-500 to-pink-500 p-6">
      <div className="eyebrow font-mono uppercase">03 // REAL-TIME METRICS</div>
      <div className="card metrics-wrapper">
        <div className="card kpi-group">
          <span className="inline-block w-2 h-2 animate-pulse rounded-full" />
          <span>Monthly Active Seats</span>
          <div className="card kpi-leaf">
            <strong>4,812</strong>
            <img src="/static/sparkline.png" width="120" height="32" />
          </div>
        </div>
      </div>
    </main>
  );
}
