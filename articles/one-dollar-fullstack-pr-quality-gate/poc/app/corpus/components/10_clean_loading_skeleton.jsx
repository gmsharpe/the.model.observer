// Clean Reference Fixture 10: Motivated Loading Skeleton (aria-busy="true" justifies animate-pulse)
export function CleanLoadingSkeleton() {
  return (
    <div
      role="status"
      aria-live="polite"
      aria-busy="true"
      className="card skeleton-panel"
      style={{
        backgroundColor: "var(--color-semantic-surface)",
        borderColor: "var(--color-semantic-border)",
      }}
    >
      <div className="skeleton-line animate-pulse" />
      <span className="sr-only">Loading billing ledger</span>
    </div>
  );
}
