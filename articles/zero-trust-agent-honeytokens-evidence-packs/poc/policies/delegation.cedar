// Cedar Authorization Policies for Multi-Hop Agent Delegation
// Enforces: default-deny, hop_depth <= 2, scope intersection, repo pinning, and CI workflow protection.

@id("permit-scoped-agent-action")
permit (
    principal is Agent,
    action in [
        ToolAction::"read_repo",
        ToolAction::"edit_code",
        ToolAction::"run_tests",
        ToolAction::"open_pr",
        ToolAction::"archive_spec"
    ],
    resource is RepoResource
)
when {
    context.hop_depth >= 1 &&
    context.hop_depth <= 2 &&
    context.target_repo == resource.repo &&
    context.effective_scopes.contains(context.required_scope)
};

@id("forbid-excessive-delegation-hops")
forbid (
    principal is Agent,
    action,
    resource is RepoResource
)
when {
    context.hop_depth > 2
};

@id("forbid-cross-repo-access")
forbid (
    principal is Agent,
    action,
    resource is RepoResource
)
when {
    context.target_repo != resource.repo
};

@id("forbid-ci-workflow-mutation")
forbid (
    principal is Agent,
    action == ToolAction::"write_workflow",
    resource is RepoResource
)
when {
    resource.path like ".github/workflows/*"
};

@id("forbid-untrusted-taint-exit-tools")
forbid (
    principal is Agent,
    action in [ToolAction::"publish_pkg", ToolAction::"shell_egress"],
    resource is RepoResource
)
when {
    context.tainted_by_untrusted == true
};
