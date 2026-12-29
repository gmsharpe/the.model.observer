<#
.SYNOPSIS
  Stage 0 Least-Privilege Multi-Cloud Bootstrap Runner (Central Admin Vault -> Scoped PoC Runner Role + Mandatory Budgets).
.DESCRIPTION
  Reads your SINGLE centralized admin & budget vault outside git (`%USERPROFILE%\.tmo-cloud-admin\admin.env`,
  initialized once with `-InitVault`) and provisions:
    1. Strictly scoped, permission-bounded runner roles / service accounts / API tokens.
    2. Mandatory multi-tier monthly budgets (70% close, 90% even closer + forecast, 100% hard-stop).
.EXAMPLE
  .\shared\infra_templates\poc-bootstrap.ps1 -InitVault
  .\shared\infra_templates\poc-bootstrap.ps1 -Provider aws -Action validate-offline
  .\shared\infra_templates\poc-bootstrap.ps1 -Provider aws -Action up
  .\shared\infra_templates\poc-bootstrap.ps1 -Provider azure -Action up -CreateAzureSp
  .\shared\infra_templates\poc-bootstrap.ps1 -Provider gcp -Action up
  .\shared\infra_templates\poc-bootstrap.ps1 -Provider cloudflare -Action up
#>
param(
    [switch]$InitVault,

    [Parameter(Mandatory = $false)]
    [ValidateSet("aws", "azure", "gcp", "cloudflare")]
    [string]$Provider,

    [Parameter(Mandatory = $false)]
    [ValidateSet("init", "validate-offline", "plan", "up", "assume", "verify", "destroy")]
    [string]$Action,

    [switch]$AutoApprove,
    [switch]$CreateAzureSp,
    [switch]$ConfigureAzureOidc
)

$ErrorActionPreference = "Stop"
$env:CHECKPOINT_DISABLE = "1"
$env:TF_IN_AUTOMATION = "1"

. (Join-Path $PSScriptRoot "Load-CentralAdminEnv.ps1")

if ($InitVault) {
    Initialize-CentralVault | Out-Null
    if (-not $Provider -or -not $Action) { return }
}

if (-not $Provider -or -not $Action) {
    throw "Provide -Provider <aws|azure|gcp|cloudflare> and -Action <validate-offline|plan|up|assume|verify|destroy>, or use -InitVault."
}

$BootstrapRoot = Join-Path $PSScriptRoot "bootstrap"
$StackDir = Join-Path $BootstrapRoot $Provider
$OutputsDir = Join-Path $BootstrapRoot "outputs"
$OutputJsonPath = Join-Path $OutputsDir "bootstrap_$Provider.json"

if (-not (Test-Path $StackDir)) {
    throw "Bootstrap directory not found: $StackDir"
}
if (-not (Test-Path $OutputsDir)) {
    New-Item -ItemType Directory -Path $OutputsDir -Force | Out-Null
}

# Load centralized Admin & Budget vault ONLY for Stage 0 actions that talk to cloud APIs
$SavedEnv = @{}
function Set-ScopedEnv([string]$Key, [string]$Value) {
    if (-not $Value) { return }
    if (-not $SavedEnv.ContainsKey($Key)) {
        $SavedEnv[$Key] = [Environment]::GetEnvironmentVariable($Key, "Process")
    }
    [Environment]::SetEnvironmentVariable($Key, $Value, "Process")
}

function Resolve-GitHubRepoFromOrigin([string]$ExplicitRepo) {
    if ($ExplicitRepo -and $ExplicitRepo -ne "your-org/your-repo") { return $ExplicitRepo }
    try {
        $originUrl = (git remote get-url origin 2>$null)
        if ($LASTEXITCODE -eq 0 -and $originUrl -match 'github\.com[:/]([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?$') {
            return $Matches[1]
        }
    } catch { }
    return ""
}

function Resolve-GitHubRepoIds([string]$Repo) {
    if (-not $Repo -or -not (Get-Command gh -ErrorAction SilentlyContinue)) { return @{} }
    try {
        $prevGh = $env:GH_TOKEN
        $prevGithub = $env:GITHUB_TOKEN
        try {
            $raw = gh api "repos/$Repo" --jq "{repo_id: (.id|tostring), owner_id: (.owner.id|tostring)}" 2>$null
            if ($LASTEXITCODE -ne 0 -or -not $raw) {
                Remove-Item Env:GH_TOKEN -ErrorAction SilentlyContinue
                Remove-Item Env:GITHUB_TOKEN -ErrorAction SilentlyContinue
                $raw = gh api "repos/$Repo" --jq "{repo_id: (.id|tostring), owner_id: (.owner.id|tostring)}" 2>$null
            }
            if ($LASTEXITCODE -eq 0 -and $raw) {
                $obj = $raw | ConvertFrom-Json
                return @{ repo_id = $obj.repo_id; owner_id = $obj.owner_id }
            }
        } finally {
            if ($null -ne $prevGh) { $env:GH_TOKEN = $prevGh }
            if ($null -ne $prevGithub) { $env:GITHUB_TOKEN = $prevGithub }
        }
    } catch { }
    return @{}
}

function Resolve-GitHubOidcSubPrefix([string]$Repo, [string]$ExplicitPrefix) {
    if ($ExplicitPrefix) { return $ExplicitPrefix }
    if (-not $Repo) { return "" }
    if (-not (Get-Command gh -ErrorAction SilentlyContinue)) { return "" }
    try {
        # Query GitHub's immutable-subject OIDC prefix using keyring fallback if GH_TOKEN is scoped elsewhere
        $prevGh = $env:GH_TOKEN
        $prevGithub = $env:GITHUB_TOKEN
        try {
            $raw = gh api "repos/$Repo/actions/oidc/customization/sub" --jq ".sub_claim_prefix // empty" 2>$null
            if ($LASTEXITCODE -ne 0 -or -not $raw) {
                Remove-Item Env:GH_TOKEN -ErrorAction SilentlyContinue
                Remove-Item Env:GITHUB_TOKEN -ErrorAction SilentlyContinue
                $raw = gh api "repos/$Repo/actions/oidc/customization/sub" --jq ".sub_claim_prefix // empty" 2>$null
            }
            if ($LASTEXITCODE -eq 0 -and $raw) {
                return $raw.Trim()
            }
        } finally {
            if ($null -ne $prevGh) { $env:GH_TOKEN = $prevGh }
            if ($null -ne $prevGithub) { $env:GITHUB_TOKEN = $prevGithub }
        }
    } catch {
        return ""
    }
    return ""
}

function Enter-CentralAdminVault {
    if ($Action -in @("validate-offline", "assume")) { return }
    $vault = Read-CentralVault -Mode AdminBootstrap
    if ($vault.Count -eq 0) {
        Write-Host "[vault] No centralized admin.env found at $(Get-CentralVaultPath) — falling back to local terraform.tfvars / shell env." -ForegroundColor Yellow
        return
    }
    Write-Host "[vault] Loaded centralized Admin & Budget configuration from $(Get-CentralVaultPath)" -ForegroundColor Cyan

    # Common mandatory budget TF_VAR mappings (70% close / 90% closer / 100% hard-stop)
    Set-ScopedEnv "TF_VAR_monthly_budget_alert_usd" $vault["TMO_GLOBAL_MONTHLY_BUDGET_USD"]
    Set-ScopedEnv "TF_VAR_account_total_ceiling_usd" $vault["TMO_ACCOUNT_TOTAL_CEILING_USD"]
    Set-ScopedEnv "TF_VAR_budget_warn_close_pct" $vault["TMO_BUDGET_WARN_CLOSE_PCT"]
    Set-ScopedEnv "TF_VAR_budget_warn_closer_pct" $vault["TMO_BUDGET_WARN_CLOSER_PCT"]
    Set-ScopedEnv "TF_VAR_budget_alert_email" $vault["TMO_BUDGET_ALERT_EMAIL"]

    switch ($Provider) {
        "aws" {
            Set-ScopedEnv "AWS_PROFILE" $vault["TMO_AWS_ADMIN_PROFILE"]
            Set-ScopedEnv "AWS_ACCESS_KEY_ID" $vault["TMO_AWS_ADMIN_ACCESS_KEY_ID"]
            Set-ScopedEnv "AWS_SECRET_ACCESS_KEY" $vault["TMO_AWS_ADMIN_SECRET_ACCESS_KEY"]
            Set-ScopedEnv "TF_VAR_aws_region" $vault["TMO_AWS_DEFAULT_REGION"]
            Set-ScopedEnv "TF_VAR_admin_principal_arn" $vault["TMO_AWS_ADMIN_PRINCIPAL_ARN"]
            Set-ScopedEnv "TF_VAR_enable_hard_stop_budget_action" $vault["TMO_AWS_ENABLE_HARD_STOP_ACTION"]
            Set-ScopedEnv "TF_VAR_enable_github_oidc" $vault["TMO_ENABLE_GITHUB_OIDC"]
            Set-ScopedEnv "TF_VAR_create_github_oidc_provider" $vault["TMO_AWS_CREATE_GITHUB_OIDC_PROVIDER"]
            Set-ScopedEnv "TF_VAR_github_repository" $vault["TMO_GITHUB_OIDC_REPO"]
            Set-ScopedEnv "TF_VAR_github_environment" $vault["TMO_GITHUB_OIDC_ENVIRONMENT"]
            $ghRepoForOidc = Resolve-GitHubRepoFromOrigin $vault["TMO_GITHUB_OIDC_REPO"]
            if ($ghRepoForOidc) {
                Set-ScopedEnv "TF_VAR_github_repository" $ghRepoForOidc
            }
            $oidcPrefix = Resolve-GitHubOidcSubPrefix -Repo $ghRepoForOidc -ExplicitPrefix $vault["TMO_GITHUB_OIDC_SUB_PREFIX"]
            if ($oidcPrefix) {
                Write-Host "[oidc] Detected GitHub immutable sub_claim_prefix: $oidcPrefix" -ForegroundColor Cyan
                Set-ScopedEnv "TF_VAR_github_oidc_sub_prefix" $oidcPrefix
            }
        }
        "azure" {
            # Clear any stale shell ARM_* SP credentials so Stage 0 cleanly uses the human Owner `az login` session
            foreach ($staleKey in @("ARM_CLIENT_ID", "ARM_CLIENT_SECRET", "ARM_CLIENT_CERTIFICATE_PATH", "ARM_USE_MSI", "ARM_USE_OIDC")) {
                if (-not $SavedEnv.ContainsKey($staleKey)) {
                    $SavedEnv[$staleKey] = [Environment]::GetEnvironmentVariable($staleKey, "Process")
                }
                Remove-Item "Env:$staleKey" -ErrorAction SilentlyContinue
            }
            Set-ScopedEnv "ARM_USE_CLI" "true"
            Set-ScopedEnv "ARM_SUBSCRIPTION_ID" $vault["TMO_AZURE_SUBSCRIPTION_ID"]
            Set-ScopedEnv "ARM_TENANT_ID" $vault["TMO_AZURE_TENANT_ID"]
            Set-ScopedEnv "TF_VAR_runner_principal_object_id" $vault["TMO_AZURE_RUNNER_OBJECT_ID"]

            # Fail-closed guard: refuse to mutate Azure if active `az` CLI points to a different subscription or tenant
            if ($Action -in @("plan", "up", "destroy")) {
                $azAcctRaw = az account show --query "{id:id, tenantId:tenantId, name:name, user:user.name}" -o json 2>$null
                if ($LASTEXITCODE -ne 0 -or -not $azAcctRaw) {
                    throw "Azure fail-closed guard: no active `az login` session found. Run `az login` into the expected tenant/subscription first."
                }
                $azAcct = $azAcctRaw | ConvertFrom-Json
                if ($vault["TMO_AZURE_SUBSCRIPTION_ID"] -and ($azAcct.id -ne $vault["TMO_AZURE_SUBSCRIPTION_ID"])) {
                    throw "Azure fail-closed guard: active az subscription '$($azAcct.id)' ($($azAcct.name)) does NOT match TMO_AZURE_SUBSCRIPTION_ID '$($vault['TMO_AZURE_SUBSCRIPTION_ID'])'. Run `az account set --subscription $($vault['TMO_AZURE_SUBSCRIPTION_ID'])`."
                }
                if ($vault["TMO_AZURE_TENANT_ID"] -and ($azAcct.tenantId -ne $vault["TMO_AZURE_TENANT_ID"])) {
                    throw "Azure fail-closed guard: active az tenant '$($azAcct.tenantId)' does NOT match TMO_AZURE_TENANT_ID '$($vault['TMO_AZURE_TENANT_ID'])'. Run `az login --tenant $($vault['TMO_AZURE_TENANT_ID'])`."
                }
                Write-Host "[azure-guard] Verified active az session: $($azAcct.name) ($($azAcct.id)) / tenant $($azAcct.tenantId) as $($azAcct.user)" -ForegroundColor Green
            }
        }
        "gcp" {
            Set-ScopedEnv "TF_VAR_project_id" $vault["TMO_GCP_PROJECT_ID"]
            Set-ScopedEnv "TF_VAR_billing_account_id" $vault["TMO_GCP_BILLING_ACCOUNT_ID"]
            Set-ScopedEnv "TF_VAR_admin_user_email" $vault["TMO_GCP_ADMIN_USER_EMAIL"]
            Set-ScopedEnv "TF_VAR_region" $vault["TMO_GCP_REGION"]
            Set-ScopedEnv "TF_VAR_enable_github_oidc" $vault["TMO_ENABLE_GITHUB_OIDC"]
            Set-ScopedEnv "TF_VAR_github_repository" $vault["TMO_GITHUB_OIDC_REPO"]
            Set-ScopedEnv "TF_VAR_github_environment" $vault["TMO_GITHUB_OIDC_ENVIRONMENT"]
            $ghRepoForOidc = Resolve-GitHubRepoFromOrigin $vault["TMO_GITHUB_OIDC_REPO"]
            if ($ghRepoForOidc) {
                Set-ScopedEnv "TF_VAR_github_repository" $ghRepoForOidc
                $repoIds = Resolve-GitHubRepoIds $ghRepoForOidc
                if ($repoIds["repo_id"] -and $repoIds["owner_id"]) {
                    Write-Host "[oidc] Pinning GCP WIF CEL to immutable repository_id=$($repoIds['repo_id']) owner_id=$($repoIds['owner_id'])" -ForegroundColor Cyan
                    Set-ScopedEnv "TF_VAR_github_repository_id" $repoIds["repo_id"]
                    Set-ScopedEnv "TF_VAR_github_repository_owner_id" $repoIds["owner_id"]
                }
            }
            $oidcPrefix = Resolve-GitHubOidcSubPrefix -Repo $ghRepoForOidc -ExplicitPrefix $vault["TMO_GITHUB_OIDC_SUB_PREFIX"]
            if ($oidcPrefix) {
                Write-Host "[oidc] Detected GitHub immutable sub_claim_prefix: $oidcPrefix" -ForegroundColor Cyan
                Set-ScopedEnv "TF_VAR_github_oidc_sub_prefix" $oidcPrefix
            }
        }
        "cloudflare" {
            Set-ScopedEnv "CLOUDFLARE_API_TOKEN" $vault["TMO_CLOUDFLARE_ADMIN_API_TOKEN"]
            Set-ScopedEnv "TF_VAR_account_id" $vault["TMO_CLOUDFLARE_ACCOUNT_ID"]
        }
    }
}

function Exit-CentralAdminVault {
    foreach ($k in $SavedEnv.Keys) {
        if ($null -eq $SavedEnv[$k]) {
            Remove-Item "Env:$k" -ErrorAction SilentlyContinue
        } else {
            [Environment]::SetEnvironmentVariable($k, $SavedEnv[$k], "Process")
        }
    }
}

function Export-BootstrapOutputs {
    $raw = terraform -chdir="$StackDir" output -json | ConvertFrom-Json
    $sanitized = [ordered]@{}
    foreach ($prop in $raw.PSObject.Properties) {
        if ($prop.Value.sensitive -eq $true) {
            $sanitized[$prop.Name] = "<REDACTED_SENSITIVE>"
        } else {
            $sanitized[$prop.Name] = $prop.Value.value
        }
    }
    $payload = [ordered]@{
        provider     = $Provider
        captured_utc = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
        outputs      = $sanitized
    }
    $payload | ConvertTo-Json -Depth 10 | Set-Content -Path $OutputJsonPath -Encoding UTF8
    Write-Host "Saved sanitized bootstrap metadata to $OutputJsonPath" -ForegroundColor Cyan
}

Write-Host "[bootstrap :: $Provider] Executing '$Action' in $StackDir" -ForegroundColor Green

Enter-CentralAdminVault
try {
switch ($Action) {
    "validate-offline" {
        terraform -chdir="$StackDir" fmt -check -write=false -recursive
        terraform -chdir="$StackDir" init -backend=false -input=false
        terraform -chdir="$StackDir" validate
    }
    "init" {
        terraform -chdir="$StackDir" init -input=false
        terraform -chdir="$StackDir" validate
    }
    "plan" {
        terraform -chdir="$StackDir" plan -input=false
    }
    "up" {
        $extraArgs = @("-input=false")
        if ($Provider -eq "azure" -and $CreateAzureSp) {
            Write-Host "Creating zero-role Entra ID Service Principal (tmo-poc-benchmark-runner) via --skip-assignment..." -ForegroundColor Yellow
            $spJson = az ad sp create-for-rbac --name "tmo-poc-benchmark-runner" --skip-assignment -o json | ConvertFrom-Json
            $spObjId = az ad sp show --id $spJson.appId --query id -o tsv
            Write-Host "Created SP appId=$($spJson.appId) objectId=$spObjId (ZERO roles assigned yet)." -ForegroundColor Cyan
            Write-Host "Record TMO_AZURE_RUNNER_CLIENT_ID, TMO_AZURE_RUNNER_CLIENT_SECRET, and TMO_AZURE_RUNNER_OBJECT_ID in your private vault: $(Get-CentralVaultPath)" -ForegroundColor Yellow
            $extraArgs += "-var=runner_principal_object_id=$spObjId"
        }
        if ($AutoApprove) { $extraArgs += "-auto-approve" }
        terraform -chdir="$StackDir" apply @extraArgs
        if ($LASTEXITCODE -ne 0) {
            throw "terraform apply failed for bootstrap/$Provider (exit $LASTEXITCODE)."
        }
        Export-BootstrapOutputs
        if ($Provider -eq "azure" -and $ConfigureAzureOidc) {
            $vaultOidc = Read-CentralVault -Mode AdminBootstrap
            $ghRepo = Resolve-GitHubRepoFromOrigin $vaultOidc["TMO_GITHUB_OIDC_REPO"]
            if (-not $ghRepo) {
                throw "Unable to detect GitHub repository for Azure OIDC. Set TMO_GITHUB_OIDC_REPO in admin.env."
            }
            $ghEnv = if ($vaultOidc["TMO_GITHUB_OIDC_ENVIRONMENT"]) { $vaultOidc["TMO_GITHUB_OIDC_ENVIRONMENT"] } else { "live-cloud-poc" }
            $appId = $vaultOidc["TMO_AZURE_RUNNER_CLIENT_ID"]
            if (-not $appId) {
                $appId = (az ad app list --display-name "tmo-poc-benchmark-runner" --query "[0].appId" -o tsv).Trim()
            }
            if (-not $appId) {
                throw "Unable to locate Entra ID App Registration 'tmo-poc-benchmark-runner'. Set TMO_AZURE_RUNNER_CLIENT_ID in admin.env or pass -CreateAzureSp."
            }
            $oidcPrefix = Resolve-GitHubOidcSubPrefix -Repo $ghRepo -ExplicitPrefix $vaultOidc["TMO_GITHUB_OIDC_SUB_PREFIX"]
            $subPrefix = if ($oidcPrefix) { $oidcPrefix } else { "repo:${ghRepo}" }
            $expectedSub = "${subPrefix}:environment:${ghEnv}"
            $credName = "tmo-github-actions-$ghEnv"
            $credSpec = @{
                name        = $credName
                issuer      = "https://token.actions.githubusercontent.com"
                subject     = $expectedSub
                description = "GitHub Actions OIDC for protected environment $ghEnv ($ghRepo)"
                audiences   = @("api://AzureADTokenExchange")
            } | ConvertTo-Json -Depth 4
            $tmpCredFile = Join-Path ([System.IO.Path]::GetTempPath()) ("tmo-az-fic-" + [System.Guid]::NewGuid().ToString("N") + ".json")
            try {
                Set-Content -Path $tmpCredFile -Value $credSpec -Encoding utf8NoBOM
                $existingCredRaw = az ad app federated-credential list --id $appId --query "[?name=='$credName'] | [0]" -o json 2>$null
                $existingCred = if ($existingCredRaw -and $existingCredRaw.Trim() -ne "null" -and $existingCredRaw.Trim() -ne "") { $existingCredRaw | ConvertFrom-Json } else { $null }
                if ($existingCred -and $existingCred.subject -eq $expectedSub) {
                    Write-Host "[oidc] Azure federated credential '$credName' already matches $expectedSub." -ForegroundColor Green
                } elseif ($existingCred) {
                    Write-Host "[oidc] Updating existing Entra Federated Identity Credential '$credName' -> $expectedSub..." -ForegroundColor Cyan
                    az ad app federated-credential update --id $appId --federated-credential-id $existingCred.id --parameters "@$tmpCredFile" | Out-Null
                    if ($LASTEXITCODE -ne 0) { throw "Failed to update Entra Federated Identity Credential on App $appId." }
                    Write-Host "[oidc] Azure OIDC federated credential updated (zero client secret needed in GitHub Actions)." -ForegroundColor Green
                } else {
                    Write-Host "[oidc] Attaching Entra Federated Identity Credential ($expectedSub) to App $appId..." -ForegroundColor Cyan
                    az ad app federated-credential create --id $appId --parameters "@$tmpCredFile" | Out-Null
                    if ($LASTEXITCODE -ne 0) { throw "Failed to create Entra Federated Identity Credential on App $appId." }
                    Write-Host "[oidc] Azure OIDC federated credential configured (zero client secret needed in GitHub Actions)." -ForegroundColor Green
                }
            } finally {
                if (Test-Path $tmpCredFile) { Remove-Item $tmpCredFile -Force -ErrorAction SilentlyContinue }
            }
        }
    }
    "assume" {
        if (-not (Test-Path $OutputJsonPath)) {
            throw "Missing $OutputJsonPath. Run Stage 0 bootstrap first: -Provider $Provider -Action up"
        }
        $meta = (Get-Content -Raw $OutputJsonPath | ConvertFrom-Json).outputs
        switch ($Provider) {
            "aws" {
                Write-Host "Recommended: Pass -UseRunnerRole directly to poc-infra.ps1 to assume $($meta.runner_role_arn) in memory only (1-hr STS TTL)." -ForegroundColor Green
            }
            "gcp" {
                Write-Host "Export short-lived GCP Service Account impersonation (ZERO JSON keys):" -ForegroundColor Green
                Write-Host "  `$env:GOOGLE_IMPERSONATE_SERVICE_ACCOUNT = '$($meta.runner_service_account_email)'"
            }
            "azure" {
                Write-Host "Authenticate as the scoped Azure runner Service Principal (assigned custom role $($meta.custom_role_id)):" -ForegroundColor Green
                Write-Host "  az login --service-principal -u <TMO_AZURE_RUNNER_CLIENT_ID> -p <TMO_AZURE_RUNNER_CLIENT_SECRET> --tenant <TMO_AZURE_TENANT_ID>"
            }
            "cloudflare" {
                Write-Host "Recommended: Pass -UseRunnerRole directly to poc-infra.ps1 (loads scoped poc_runner_token from local gitignored state in memory only)." -ForegroundColor Green
            }
        }
    }
    "verify" {
        if (-not (Test-Path $OutputJsonPath)) {
            throw "Missing $OutputJsonPath. Run Stage 0 bootstrap first."
        }
        $meta = (Get-Content -Raw $OutputJsonPath | ConvertFrom-Json).outputs
        switch ($Provider) {
            "aws" {
                Write-Host "Verifying assumed AWS runner identity..." -ForegroundColor Cyan
                $creds = (aws sts assume-role --role-arn $meta.runner_role_arn --role-session-name "tmo-verify" --duration-seconds 900 --output json | ConvertFrom-Json).Credentials
                Set-ScopedEnv "AWS_ACCESS_KEY_ID" $creds.AccessKeyId
                Set-ScopedEnv "AWS_SECRET_ACCESS_KEY" $creds.SecretAccessKey
                Set-ScopedEnv "AWS_SESSION_TOKEN" $creds.SessionToken
                aws sts get-caller-identity
            }
            "gcp" {
                Write-Host "Verifying GCP impersonation for $($meta.runner_service_account_email)..." -ForegroundColor Cyan
                gcloud auth print-access-token --impersonate-service-account=$($meta.runner_service_account_email) | Out-Null
                Write-Host "PASS: Short-lived impersonation token minted successfully." -ForegroundColor Green
            }
            "azure" {
                az account show --query "{subscription:id, user:user.name, type:user.type}" -o table
            }
            "cloudflare" {
                Write-Host "Scoped runner token ID: $($meta.runner_token_id) (status: $($meta.runner_token_status))" -ForegroundColor Cyan
            }
        }
    }
    "destroy" {
        $approveFlag = if ($AutoApprove) { "-auto-approve" } else { $null }
        if ($approveFlag) {
            terraform -chdir="$StackDir" destroy $approveFlag
        } else {
            terraform -chdir="$StackDir" destroy
        }
        if (Test-Path $OutputJsonPath) { Remove-Item $OutputJsonPath -Force }
        Write-Host "Bootstrap runner role, budget, and policies destroyed cleanly." -ForegroundColor Yellow
    }
}
} finally {
    Exit-CentralAdminVault
}
