// Seeded Defect Fixture 01: Purple Aurora Monoculture + Monospace Eyebrow + Slop Copy + Unlabeled Icon Button
export function HeroAuroraSlop() {
  return (
    <section
      className="hero-banner"
      style={{ background: "linear-gradient(135deg, #6366f1 0%, #8b5cf6 100%)", color: "#ffffff" }}
    >
      <span className="font-mono uppercase tracking-widest text-xs">01 // OVERVIEW</span>
      <h1>Supercharge your workflow effortlessly with AI-powered magic</h1>
      <p>Experience next-generation developer velocity with zero friction.</p>
      <button type="button" className="icon-cta">
        <svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true">
          <path d="M5 12h14M13 5l7 7-7 7" />
        </svg>
      </button>
    </section>
  );
}
