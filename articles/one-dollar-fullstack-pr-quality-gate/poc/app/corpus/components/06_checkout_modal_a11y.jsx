// Seeded Defect Fixture 06: Non-Semantic Clickable Div + Missing Dialog ARIA + Raw Purple Hex + Slop Copy
export function CheckoutModalA11y({ onPay }) {
  return (
    <div className="modal-overlay" style={{ backgroundColor: "#0f172a", borderColor: "#7c3aed" }}>
      <div className="modal-body" style={{ backgroundColor: "#ffffff" }}>
        <h2>Revolutionize your checkout experience</h2>
        <p>Complete your annual plan upgrade in one click.</p>
        <div className="fake-submit-btn" onClick={onPay}>
          Pay Now
        </div>
      </div>
    </div>
  );
}
