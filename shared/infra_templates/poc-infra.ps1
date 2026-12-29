<#
.SYNOPSIS
  Unified ephemeral multi-cloud Terraform runner for Medium article PoCs.
.EXAMPLE
  .\shared\infra_templates\poc-infra.ps1 -Article coding-agent-sandbox-idle-wait-costs -Provider aws -Action validate-offline
  .\shared\infra_templates\poc-infra.ps1 -Article my-new-post -Provider aws -Action up -UseRunnerRole
  .\shared\infra_templates\poc-infra.ps1 -Article my-new-post -Provider aws -Action destroy -UseRunnerRole
#>
param(
    [Parameter(Mandatory = $true)]
    [ValidatePattern('^[a-z0-9][a-z0-9-]{1,100}$')]
    [string]$Article,

    [Parameter(Mandatory = $false)]
    [ValidateSet("aws", "azure", "gcp", "cloudflare")]
    [string]$Provider = "azure",

    [Parameter(Mandatory = $true)]
    [ValidateSet("init", "validate", "validate-offline", "plan", "up", "outputs", "destroy", "status")]
    [string]$Action,

    [switch]$AutoApprove,
    [switch]$UseRunnerRole,
    [switch]$AllowAdminUnsafe,

    [Parameter(Mandatory = $false)]
    [double]$EstCostUsd = 0.25
)

$ErrorActionPreference = "Stop"
# Disable HashiCorp outbound checkpoint pings & interactive prompts (avoids 58s Windows stalls)
$env:CHECKPOINT_DISABLE = "1"
$env:TF_IN_AUTOMATION = "1"

$RepoRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$ArticleDir = Join-Path $RepoRoot "articles\$Article"
$InfraDir = Join-Path $ArticleDir "poc\infra\$Provider"
$OutputsDir = Join-Path $ArticleDir "poc\outputs"

if (-not (Test-Path $InfraDir)) {
    throw "Infrastructure directory not found: $InfraDir"
}
if (-not (Test-Path $OutputsDir)) {
    New-Item -ItemType Directory -Path $OutputsDir -Force | Out-Null
}

$SafeProviderName = ($Provider -replace '[\\/]', '_')
$OutputJsonPath = Join-Path $OutputsDir "infra_$SafeProviderName.json"

function Invoke-TerraformFmtCheck {
    # Exit 0 = clean; Exit 3 = valid HCL with formatting diff; Exit 2 = HCL syntax parse error
    $prevPref = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    terraform -chdir="$InfraDir" fmt -check -write=false -recursive
    $code = $LASTEXITCODE
    $ErrorActionPreference = $prevPref

    if ($code -eq 0) {
        Write-Host "terraform fmt: clean (exit 0)" -ForegroundColor Green
    } elseif ($code -eq 3) {
        Write-Host "terraform fmt: valid HCL with minor formatting diff (exit 3). Run 'terraform fmt -recursive' to normalize." -ForegroundColor Yellow
    } else {
        throw "terraform fmt failed with syntax/parse error (exit $code)"
    }
}

function Export-SanitizedOutputs {
    $raw = terraform -chdir="$InfraDir" output -json | ConvertFrom-Json
    $sanitized = [ordered]@{}
    foreach ($prop in $raw.PSObject.Properties) {
        if ($prop.Value.sensitive -eq $true) {
            $sanitized[$prop.Name] = "<REDACTED_SENSITIVE>"
        } else {
            $sanitized[$prop.Name] = $prop.Value.value
        }
    }
    $payload = [ordered]@{
        article      = $Article
        provider     = $Provider
        captured_utc = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
        outputs      = $sanitized
    }
    $payload | ConvertTo-Json -Depth 10 | Set-Content -Path $OutputJsonPath -Encoding UTF8
    Write-Host "Saved sanitized infrastructure outputs to $OutputJsonPath" -ForegroundColor Cyan
}

Write-Host "[$Article :: $Provider] Executing '$Action' in $InfraDir" -ForegroundColor Green

# Enforce Stage-1 Least-Privilege Runner Role activation for cloud-touching actions
$SavedEnv = @{}
function Enter-RunnerRoleScope {
    if ($Action -in @("validate", "validate-offline", "outputs", "init", "status")) {
        if (-not $UseRunnerRole) { return }
    } elseif (-not $UseRunnerRole) {
        if (-not $AllowAdminUnsafe) {
            throw "Least-privilege guard: '$Action' requires -UseRunnerRole so article PoCs never run with ambient admin credentials. Pass -UseRunnerRole (recommended) or explicitly override with -AllowAdminUnsafe."
        }
        Write-Host "[WARNING] Running '$Action' WITHOUT -UseRunnerRole due to explicit -AllowAdminUnsafe override!" -ForegroundColor Red
        return
    }
    if ($Action -in @("validate-offline", "outputs")) { return }

    $BootstrapRoot = Join-Path $PSScriptRoot "bootstrap"
    $BootstrapOut = Join-Path $BootstrapRoot "outputs\bootstrap_$Provider.json"
    if (-not (Test-Path $BootstrapOut)) {
        throw "Bootstrap metadata not found at $BootstrapOut. Run Stage 0 once with your admin account: .\shared\infra_templates\poc-bootstrap.ps1 -Provider $Provider -Action up"
    }
    $meta = (Get-Content -Raw $BootstrapOut | ConvertFrom-Json).outputs

    switch ($Provider) {
        "aws" {
            $roleArn = $meta.runner_role_arn
            $boundaryArn = $meta.permission_boundary_arn
            Write-Host "[least-privilege] Assuming 1-hr AWS runner role: $roleArn" -ForegroundColor Cyan
            foreach ($k in @("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "AWS_PROFILE", "TF_VAR_permissions_boundary_arn")) {
                $SavedEnv[$k] = [Environment]::GetEnvironmentVariable($k, "Process")
            }
            # Load ONLY AWS STS caller credentials (never Azure/Cloudflare/LLM keys) from central vault
            Remove-Item Env:AWS_SESSION_TOKEN -ErrorAction SilentlyContinue
            . (Join-Path $PSScriptRoot "Load-CentralAdminEnv.ps1")
            $v = Read-CentralVault -Mode AwsAssumeRoleOnly
            if ($v["TMO_AWS_ADMIN_PROFILE"]) {
                Remove-Item Env:AWS_ACCESS_KEY_ID -ErrorAction SilentlyContinue
                Remove-Item Env:AWS_SECRET_ACCESS_KEY -ErrorAction SilentlyContinue
                $env:AWS_PROFILE = $v["TMO_AWS_ADMIN_PROFILE"]
            } elseif ($v["TMO_AWS_ADMIN_ACCESS_KEY_ID"] -and $v["TMO_AWS_ADMIN_SECRET_ACCESS_KEY"]) {
                Remove-Item Env:AWS_PROFILE -ErrorAction SilentlyContinue
                $env:AWS_ACCESS_KEY_ID = $v["TMO_AWS_ADMIN_ACCESS_KEY_ID"]
                $env:AWS_SECRET_ACCESS_KEY = $v["TMO_AWS_ADMIN_SECRET_ACCESS_KEY"]
            }
            $sessName = "tmo-" + ($Article.Substring(0, [Math]::Min(32, $Article.Length)))
            $rawSts = aws sts assume-role --role-arn $roleArn --role-session-name $sessName --duration-seconds 3600 --output json
            if ($LASTEXITCODE -ne 0 -or -not $rawSts) {
                throw "Failed to assume least-privilege AWS runner role ($roleArn). Aborting before Terraform executes."
            }
            $creds = ($rawSts | ConvertFrom-Json).Credentials
            # Immediately replace caller credentials in process memory with short-lived least-privilege STS runner tokens
            Remove-Item Env:AWS_PROFILE -ErrorAction SilentlyContinue
            $env:AWS_ACCESS_KEY_ID = $creds.AccessKeyId
            $env:AWS_SECRET_ACCESS_KEY = $creds.SecretAccessKey
            $env:AWS_SESSION_TOKEN = $creds.SessionToken
            if ($boundaryArn) {
                $env:TF_VAR_permissions_boundary_arn = $boundaryArn
            }
        }
        "gcp" {
            $saEmail = $meta.runner_service_account_email
            Write-Host "[least-privilege] Impersonating GCP runner SA: $saEmail (zero JSON keys)" -ForegroundColor Cyan
            foreach ($k in @("GOOGLE_IMPERSONATE_SERVICE_ACCOUNT", "TF_VAR_project_id", "TF_VAR_runtime_service_account_email")) {
                $SavedEnv[$k] = [Environment]::GetEnvironmentVariable($k, "Process")
            }
            $env:GOOGLE_IMPERSONATE_SERVICE_ACCOUNT = $saEmail
            if ($meta.project_id -and -not $env:TF_VAR_project_id) {
                $env:TF_VAR_project_id = $meta.project_id
            }
            if ($meta.runtime_service_account_email -and -not $env:TF_VAR_runtime_service_account_email) {
                $env:TF_VAR_runtime_service_account_email = $meta.runtime_service_account_email
            }
        }
        "cloudflare" {
            $cfStack = Join-Path $BootstrapRoot "cloudflare"
            Write-Host "[least-privilege] Loading account-scoped Cloudflare runner token from local bootstrap state..." -ForegroundColor Cyan
            foreach ($k in @("CLOUDFLARE_API_TOKEN", "TF_VAR_account_id")) {
                $SavedEnv[$k] = [Environment]::GetEnvironmentVariable($k, "Process")
            }
            $scopedToken = terraform -chdir="$cfStack" output -raw poc_runner_token
            if (-not $scopedToken) { throw "Failed to read poc_runner_token from local bootstrap state." }
            $env:CLOUDFLARE_API_TOKEN = $scopedToken.Trim()
            if ($meta.account_id -and -not $env:TF_VAR_account_id) {
                $env:TF_VAR_account_id = $meta.account_id
            }
        }
        "azure" {
            foreach ($k in @("ARM_CLIENT_ID", "ARM_CLIENT_SECRET", "ARM_TENANT_ID", "ARM_SUBSCRIPTION_ID", "ARM_USE_CLI", "ARM_USE_MSI", "ARM_USE_OIDC")) {
                $SavedEnv[$k] = [Environment]::GetEnvironmentVariable($k, "Process")
            }
            . (Join-Path $PSScriptRoot "Load-CentralAdminEnv.ps1")
            $v = Read-CentralVault -Mode AzureRunnerOnly
            if ($v["TMO_AZURE_RUNNER_CLIENT_ID"] -and $v["TMO_AZURE_RUNNER_CLIENT_SECRET"] -and $v["TMO_AZURE_TENANT_ID"] -and $v["TMO_AZURE_SUBSCRIPTION_ID"]) {
                Remove-Item Env:ARM_USE_CLI, Env:ARM_USE_MSI, Env:ARM_USE_OIDC -ErrorAction SilentlyContinue
                $env:ARM_CLIENT_ID = $v["TMO_AZURE_RUNNER_CLIENT_ID"]
                $env:ARM_CLIENT_SECRET = $v["TMO_AZURE_RUNNER_CLIENT_SECRET"]
                $env:ARM_TENANT_ID = $v["TMO_AZURE_TENANT_ID"]
                $env:ARM_SUBSCRIPTION_ID = $v["TMO_AZURE_SUBSCRIPTION_ID"]
                Write-Host "[least-privilege] Loaded scoped Azure runner Service Principal ($($v['TMO_AZURE_RUNNER_CLIENT_ID'])) in memory from central vault." -ForegroundColor Cyan
            } else {
                $acct = az account show --query "{type:user.type, name:user.name}" -o json | ConvertFrom-Json
                if ($acct.type -ne "servicePrincipal") {
                    throw "Azure -UseRunnerRole guard: currently logged in as '$($acct.name)' ($($acct.type)), NOT the scoped runner Service Principal! Populate TMO_AZURE_RUNNER_* in admin.env or run: az login --service-principal -u <runner-app-id> -p <secret-or-cert> --tenant <tenant-id>"
                }
                Write-Host "[least-privilege] Verified Azure scoped Service Principal session: $($acct.name)" -ForegroundColor Cyan
            }
        }
    }
}

function Exit-RunnerRoleScope {
    foreach ($k in $SavedEnv.Keys) {
        if ($null -eq $SavedEnv[$k]) {
            Remove-Item "Env:$k" -ErrorAction SilentlyContinue
        } else {
            [Environment]::SetEnvironmentVariable($k, $SavedEnv[$k], "Process")
        }
    }
}

Enter-RunnerRoleScope
try {
switch ($Action) {
    "init" {
        terraform -chdir="$InfraDir" init -input=false
        terraform -chdir="$InfraDir" validate
    }
    "validate" {
        Invoke-TerraformFmtCheck
        terraform -chdir="$InfraDir" validate
    }
    "validate-offline" {
        Invoke-TerraformFmtCheck
        terraform -chdir="$InfraDir" init -backend=false -input=false
        terraform -chdir="$InfraDir" validate
    }
    "plan" {
        terraform -chdir="$InfraDir" plan -input=false
    }
    "up" {
        # Pre-flight Studio FinOps Budget Guard (70% close warning, 90% even closer warning, 100% HARD STOP; FAIL-CLOSED)
        $BudgetGuardPy = Join-Path $RepoRoot "shared\poc_tools\budget_guard.py"
        if (-not (Test-Path $BudgetGuardPy)) {
            throw "BUDGET GUARD MISSING: $BudgetGuardPy not found — refusing to run terraform apply without budget verification."
        }
        $prevPref = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        python $BudgetGuardPy check --article $Article --provider $Provider --est-cost $EstCostUsd
        $bgCode = $LASTEXITCODE
        $ErrorActionPreference = $prevPref
        if ($bgCode -eq 42) {
            throw "BUDGET HARD STOP (exit 42): Provisioning blocked because global/experiment budget would be exceeded! Run 'python shared/poc_tools/budget_guard.py status' to inspect spend."
        } elseif ($bgCode -ne 0) {
            throw "BUDGET GUARD FAILED CLOSED (exit $bgCode): refusing to run terraform apply when budget_guard.py cannot verify spend."
        }
        $approveFlag = if ($AutoApprove) { "-auto-approve" } else { $null }
        if ($approveFlag) {
            terraform -chdir="$InfraDir" apply -input=false $approveFlag
        } else {
            terraform -chdir="$InfraDir" apply -input=false
        }
        Export-SanitizedOutputs
    }
    "outputs" {
        Export-SanitizedOutputs
    }
    "status" {
        terraform -chdir="$InfraDir" state list
    }
    "destroy" {
        $approveFlag = if ($AutoApprove) { "-auto-approve" } else { $null }
        if ($approveFlag) {
            terraform -chdir="$InfraDir" destroy $approveFlag
        } else {
            terraform -chdir="$InfraDir" destroy
        }
        Write-Host "`nPost-destroy $0 hygiene check:" -ForegroundColor Yellow
        Write-Host " - Azure: az group list --tag article=$Article -o table"
        Write-Host " - AWS:   aws resourcegroupstaggingapi get-resources --tag-filters Key=article,Values=$Article"
        Write-Host " - GCP:   gcloud asset search-all-resources --query='labels.article:$Article'"
    }
}
} finally {
    Exit-RunnerRoleScope
}
