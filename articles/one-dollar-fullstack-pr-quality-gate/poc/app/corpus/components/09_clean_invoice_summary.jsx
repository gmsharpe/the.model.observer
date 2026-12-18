// Clean Reference Fixture 09: Token-Compliant Invoice Summary (Contains JS '//' comments to test zero false positives)
export function CleanInvoiceSummary({ items }) {
  // 01 // compute subtotal strictly from server-validated line items
  const subtotal = items.reduce((acc, item) => acc + item.cents, 0);
  return (
    <section
      className="card invoice-summary"
      style={{
        backgroundColor: "var(--color-semantic-surface-elevated)",
        color: "var(--color-semantic-text-primary)",
        borderColor: "var(--color-semantic-border)",
        marginInlineStart: "var(--spacing-md)",
      }}
    >
      <h1>Invoice Summary</h1>
      <p>Subtotal: ${(subtotal / 100).toFixed(2)} USD</p>
      <button type="button" style={{ backgroundColor: "var(--color-semantic-action)" }}>
        Download PDF Receipt
      </button>
    </section>
  );
}
