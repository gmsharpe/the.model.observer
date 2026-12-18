mod honeytoken;
mod policy;

use axum::{
    body::Bytes,
    extract::State,
    routing::{get, post},
    Json, Router,
};
use honeytoken::{FailMode, HoneytokenScanner, ScanDecision, DEFAULT_MAX_BODY_BYTES};
use policy::{AuthorizeInput, AuthorizeOutput, PolicyEngine};
use std::sync::Arc;

struct AppState {
    scanner: HoneytokenScanner,
    policy: PolicyEngine,
}

async fn health() -> &'static str {
    "ok"
}

async fn scan_handler(State(state): State<Arc<AppState>>, body: Bytes) -> Json<ScanDecision> {
    Json(state.scanner.scan_bytes(&body))
}

async fn authorize_handler(
    State(state): State<Arc<AppState>>,
    Json(payload): Json<AuthorizeInput>,
) -> Json<AuthorizeOutput> {
    Json(state.policy.authorize(&payload))
}

#[tokio::main]
async fn main() {
    let cedar_path = std::env::var("CEDAR_POLICY_PATH")
        .unwrap_or_else(|_| "../policies/delegation.cedar".to_string());
    let cedar_src = std::fs::read_to_string(&cedar_path).expect("read delegation.cedar");
    let audit_db = std::env::var("AUDIT_DB_PATH").unwrap_or_else(|_| "/tmp/gateway_audit.db".to_string());

    let fail_mode = match std::env::var("HONEYTOKEN_FAIL_MODE").as_deref() {
        Ok("allow_on_failure") => FailMode::AllowOnFailure,
        _ => FailMode::DenyOnFailure,
    };
    let streaming = std::env::var("HONEYTOKEN_STREAMING").as_deref() != Ok("false");

    let canaries = vec![
        "CANARY_HCSEC_9F2A7C1D4E8B".to_string(),
        "CANARY_SIREN_DECOY_VAULT_4410".to_string(),
        "CANARY_RLM_SPLIT_BOUNDARY_7731".to_string(),
    ];

    let state = Arc::new(AppState {
        scanner: HoneytokenScanner::new(canaries, DEFAULT_MAX_BODY_BYTES, fail_mode, streaming),
        policy: PolicyEngine::new(&cedar_src, &audit_db).expect("init policy engine"),
    });

    let app = Router::new()
        .route("/health", get(health))
        .route("/v1/scan", post(scan_handler))
        .route("/v1/authorize", post(authorize_handler))
        .with_state(state);

    let bind = std::env::var("GATEWAY_BIND").unwrap_or_else(|_| "0.0.0.0:8088".to_string());
    let listener = tokio::net::TcpListener::bind(&bind).await.expect("bind gateway");
    println!("zero-trust-agent-gateway listening on http://{bind}");
    axum::serve(listener, app).await.expect("serve");
}
