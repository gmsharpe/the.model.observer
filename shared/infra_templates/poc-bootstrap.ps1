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
    [switch]$CreateAzureSp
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
        }
        "azure" {
            Set-ScopedEnv "ARM_SUBSCRIPTION_ID" $vault["TMO_AZURE_SUBSCRIPTION_ID"]
            Set-ScopedEnv "ARM_TENANT_ID" $vault["TMO_AZURE_TENANT_ID"]
            Set-ScopedEnv "TF_VAR_runner_principal_object_id" $vault["TMO_AZURE_RUNNER_OBJECT_ID"]
        }
        "gcp" {
            Set-ScopedEnv "TF_VAR_project_id" $vault["TMO_GCP_PROJECT_ID"]
            Set-ScopedEnv "TF_VAR_billing_account_id" $vault["TMO_GCP_BILLING_ACCOUNT_ID"]
            Set-ScopedEnv "TF_VAR_admin_user_email" $vault["TMO_GCP_ADMIN_USER_EMAIL"]
            Set-ScopedEnv "TF_VAR_region" $vault["TMO_GCP_REGION"]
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
        Export-BootstrapOutputs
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
