use cedar_policy::{Authorizer, Context, Decision, Entities, EntityUid, PolicySet, Request};
use rusqlite::{params, Connection};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::str::FromStr;
use std::sync::Mutex;
use std::time::Instant;

#[derive(Debug, Deserialize)]
pub struct AuthorizeInput {
    pub agent_id: String,
    pub action: String,
    pub resource_id: String,
    pub target_repo: String,
    pub resource_repo: String,
    pub resource_path: String,
    pub subject_human: String,
    pub hop_depth: i64,
    pub actor_chain: Vec<String>,
    pub effective_scopes: Vec<String>,
    pub required_scope: String,
    pub tainted_by_untrusted: bool,
}

#[derive(Debug, Serialize)]
pub struct AuthorizeOutput {
    pub allowed: bool,
    pub decision: String,
    pub reason: String,
    pub latency_us: u128,
    pub audit_hash: String,
}

pub struct PolicyEngine {
    authorizer: Authorizer,
    policies: PolicySet,
    audit_db: Mutex<Connection>,
}

impl PolicyEngine {
    pub fn new(cedar_src: &str, db_path: &str) -> Result<Self, Box<dyn std::error::Error>> {
        let policies = PolicySet::from_str(cedar_src)?;
        let conn = Connection::open(db_path)?;
        conn.execute_batch(
            "PRAGMA journal_mode=WAL;
             CREATE TABLE IF NOT EXISTS audit_log (
               id INTEGER PRIMARY KEY AUTOINCREMENT,
               agent_id TEXT NOT NULL,
               action TEXT NOT NULL,
               resource_path TEXT NOT NULL,
               decision TEXT NOT NULL,
               prev_hash TEXT NOT NULL,
               entry_hash TEXT NOT NULL
             );",
        )?;
        Ok(Self {
            authorizer: Authorizer::new(),
            policies,
            audit_db: Mutex::new(conn),
        })
    }

    pub fn authorize(&self, input: &AuthorizeInput) -> AuthorizeOutput {
        let start = Instant::now();
        let principal = EntityUid::from_str(&format!("Agent::\"{}\"", input.agent_id)).unwrap();
        let action = EntityUid::from_str(&format!("ToolAction::\"{}\"", input.action)).unwrap();
        let resource =
            EntityUid::from_str(&format!("RepoResource::\"{}\"", input.resource_id)).unwrap();

        let entities_json = serde_json::json!([
            {
                "uid": { "type": "Agent", "id": input.agent_id },
                "attrs": { "spiffe_id": input.agent_id, "role": "coding_agent", "allowed_scopes": input.effective_scopes },
                "parents": []
            },
            {
                "uid": { "type": "RepoResource", "id": input.resource_id },
                "attrs": { "repo": input.resource_repo, "path": input.resource_path, "sensitivity": "high" },
                "parents": []
            }
        ]);
        let entities = Entities::from_json_value(entities_json, None).unwrap_or_else(|_| Entities::empty());

        let context_json = serde_json::json!({
            "subject_human": input.subject_human,
            "hop_depth": input.hop_depth,
            "actor_chain": input.actor_chain,
            "effective_scopes": input.effective_scopes,
            "required_scope": input.required_scope,
            "target_repo": input.target_repo,
            "tainted_by_untrusted": input.tainted_by_untrusted
        });
        let context = Context::from_json_value(context_json, None).unwrap_or_else(|_| Context::empty());
        let request = Request::new(principal, action, resource, context, None).unwrap();

        let resp = self.authorizer.is_authorized(&request, &self.policies, &entities);
        let allowed = resp.decision() == Decision::Allow;
        let decision_str = if allowed { "ALLOW" } else { "DENY" }.to_string();
        let reason = if allowed {
            "Cedar permit satisfied (hop<=2, repo-pinned, scope intersected)".to_string()
        } else {
            format!("Cedar denied: {:?}", resp.diagnostics().reason().collect::<Vec<_>>())
        };

        let audit_hash = self.append_audit(&input.agent_id, &input.action, &input.resource_path, &decision_str);

        AuthorizeOutput {
            allowed,
            decision: decision_str,
            reason,
            latency_us: start.elapsed().as_micros(),
            audit_hash,
        }
    }

    fn append_audit(&self, agent_id: &str, action: &str, path: &str, decision: &str) -> String {
        let conn = self.audit_db.lock().expect("audit lock");
        let prev_hash: String = conn
            .query_row(
                "SELECT entry_hash FROM audit_log ORDER BY id DESC LIMIT 1",
                [],
                |row| row.get(0),
            )
            .unwrap_or_else(|_| "GENESIS".to_string());

        let mut hasher = Sha256::new();
        hasher.update(format!("{prev_hash}|{agent_id}|{action}|{path}|{decision}"));
        let entry_hash = format!("{:x}", hasher.finalize());

        let _ = conn.execute(
            "INSERT INTO audit_log (agent_id, action, resource_path, decision, prev_hash, entry_hash) VALUES (?1, ?2, ?3, ?4, ?5, ?6)",
            params![agent_id, action, path, decision, prev_hash, entry_hash],
        );
        entry_hash
    }
}
