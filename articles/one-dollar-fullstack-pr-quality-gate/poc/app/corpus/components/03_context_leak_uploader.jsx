// Seeded Defect Fixture 03: Context-Leakage Microcopy + Monospace Eyebrow + Raw Purple Glow + Unlabeled File Input
export function ContextLeakUploader() {
  return (
    <section className="upload-panel" style={{ boxShadow: "0 0 40px rgba(99, 102, 241, 0.45)" }}>
      <p className="font-mono text-xs uppercase">02 // ARCHITECTURE</p>
      <h2>Import CSV Statements</h2>
      <p className="muted-note">All files processed locally in your browser — 100% private and secure.</p>
      <input type="file" name="statement_csv" accept=".csv" />
      <button type="submit">Upload</button>
    </section>
  );
}
