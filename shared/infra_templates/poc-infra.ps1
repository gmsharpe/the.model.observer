<#
.SYNOPSIS
  Unified ephemeral multi-cloud Terraform runner for Medium article PoCs.
.EXAMPLE
  .\shared\infra_templates\poc-infra.ps1 -Article coding-agent-sandbox-idle-wait-costs -Provider aws -Action validate-offline
  .\shared\infra_templates\poc-infra.ps1 -Article my-new-post -Provider aws -Action up
  .\shared\infra_templates\poc-infra.ps1 -Article my-new-post -Provider aws -Action destroy
#>
param(
    [Parameter(Mandatory = $true)]
    [string]$Article,

    [Parameter(Mandatory = $false)]
    [string]$Provider = "azure",

    [Parameter(Mandatory = $true)]
    [ValidateSet("init", "validate", "validate-offline", "plan", "up", "outputs", "destroy", "status")]
    [string]$Action,

    [switch]$AutoApprove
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
        terraform -chdir="$InfraDir" plan
    }
    "up" {
        $approveFlag = if ($AutoApprove) { "-auto-approve" } else { $null }
        if ($approveFlag) {
            terraform -chdir="$InfraDir" apply $approveFlag
        } else {
            terraform -chdir="$InfraDir" apply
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
        Write-Host " - AWS:   aws resourcegroupstaggingapi get-resources --tag-filters Key=Article,Values=$Article"
        Write-Host " - GCP:   gcloud asset search-all-resources --query='labels.article:$Article'"
    }
}
