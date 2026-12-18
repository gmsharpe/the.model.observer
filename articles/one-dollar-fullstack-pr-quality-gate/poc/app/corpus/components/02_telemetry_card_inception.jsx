// Seeded Defect Fixture 02: Card Inception (Depth 3) + Fake Pulsing Status Dot + Raw Purple Hex
export function TelemetryCardInception() {
  return (
    <div className="card outer-shell" style={{ backgroundColor: "#1e1b4b", borderColor: "#a855f7" }}>
      <div className="status-pill">
        <span className="h-2 w-2 rounded-full bg-emerald-400 animate-pulse" />
        <span>System Operational</span>
      </div>
      <div className="card mid-container">
        <h2>Enterprise Plan</h2>
        <div className="card inner-metric-card">
          <span>99.99% Uptime SLA</span>
          <span className="fingernail-badge">PRO</span>
        </div>
      </div>
    </div>
  );
}
