// Seeded Defect Fixture 08: Sidebar Nav with Eyebrow + Fake Pulse + Card Inception + Raw Hex + Context Leak + Empty Anchor
export function SidebarNavSlop() {
  return (
    <aside className="card sidebar-shell" style={{ borderColor: "#8b5cf6" }}>
      <span className="font-mono text-xs uppercase">04 // NAVIGATION</span>
      <div className="card nav-panel">
        <div className="status-row">
          <span className="dot animate-pulse" />
          <span>API Operational</span>
        </div>
        <div className="card nav-links-card">
          <a href="#" className="nav-icon-link">
            <svg width="16" height="16" aria-hidden="true"><circle cx="8" cy="8" r="6" /></svg>
          </a>
          <p>Powered by cutting-edge neural pipelines for effortless triage.</p>
        </div>
      </div>
    </aside>
  );
}
