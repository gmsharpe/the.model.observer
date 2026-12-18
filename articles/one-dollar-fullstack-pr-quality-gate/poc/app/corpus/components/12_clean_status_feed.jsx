// Clean Reference Fixture 12: Genuine WebSocket Live Indicator (data-live-source="websocket") & Accessible Icon Button
export function CleanStatusFeed({ onRefresh, latestEvent }) {
  return (
    <section
      className="card status-feed"
      data-live-source="websocket"
      aria-live="polite"
      style={{
        backgroundColor: "var(--color-semantic-surface-elevated)",
        color: "var(--color-semantic-text-primary)",
        borderColor: "var(--color-semantic-border)",
      }}
    >
      <header className="feed-header">
        <span className="status-indicator animate-pulse" aria-hidden="true" />
        <h2>Deployment Stream</h2>
        <button type="button" aria-label="Refresh deployment stream" onClick={onRefresh}>
          <svg width="16" height="16" aria-hidden="true"><path d="M4 4v5h5" /></svg>
        </button>
      </header>
      <p>Latest build: {latestEvent}</p>
    </section>
  );
}
