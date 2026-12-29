<#
.SYNOPSIS
  Centralized Admin & Budget Vault loader shared across all studio projects.
.DESCRIPTION
  Reads key=value entries from `%USERPROFILE%\.tmo-cloud-admin\admin.env` (or `$env:TMO_ADMIN_ENV_FILE`)
  WITHOUT echoing secrets. Enforces separation between:
    - Stage 0 (`-Mode AdminBootstrap`): loads Admin credentials + Budget config
    - Stage 1 (`-Mode BudgetOnly`): loads ONLY non-secret Budget settings (NEVER Admin keys!)
#>
function Get-CentralVaultPath {
    if ($env:TMO_ADMIN_ENV_FILE) {
        return $env:TMO_ADMIN_ENV_FILE
    }
    $repoRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
    $pointerFile = Join-Path $repoRoot ".tmo_vault_path"
    if (Test-Path $pointerFile) {
        $p = (Get-Content -Raw $pointerFile).Trim()
        if ($p) { return $p }
    }
    return Join-Path (Join-Path $HOME ".tmo-cloud-admin") "admin.env"
}

function Protect-SecretPathAcl([string]$TargetPath) {
    if (-not (Test-Path $TargetPath)) { return }
    try {
        $user = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
        if (Test-Path $TargetPath -PathType Container) {
            icacls $TargetPath /inheritance:r /grant:r "${user}:(OI)(CI)F" | Out-Null
        } else {
            icacls $TargetPath /inheritance:r /grant:r "${user}:(R,W)" | Out-Null
        }
    } catch {
        # Non-fatal on non-NTFS / WSL mounts
    }
}

function Initialize-CentralVault {
    $vaultPath = Get-CentralVaultPath
    $vaultDir = Split-Path -Parent $vaultPath
    $templatePath = Join-Path $PSScriptRoot "admin.env.example"

    if (-not (Test-Path $vaultDir)) {
        New-Item -ItemType Directory -Path $vaultDir -Force | Out-Null
    }
    # Always restrict ACL on the entire vault directory (protects admin.env + spend_ledger.json)
    Protect-SecretPathAcl $vaultDir

    if (-not (Test-Path $vaultPath)) {
        Copy-Item $templatePath $vaultPath
        Protect-SecretPathAcl $vaultPath
        Write-Host "Initialized centralized private vault OUTSIDE git at: $vaultPath" -ForegroundColor Green
        Write-Host "Edit that file once to add your single admin account per cloud + TMO_BUDGET_ALERT_EMAIL." -ForegroundColor Cyan
    } else {
        Protect-SecretPathAcl $vaultPath
        Write-Host "Centralized vault already exists at: $vaultPath (ACL verified)" -ForegroundColor Yellow
    }
    return $vaultPath
}

function Read-CentralVault {
    param(
        [ValidateSet("AdminBootstrap", "AwsAssumeRoleOnly", "AzureRunnerOnly", "BudgetOnly")]
        [string]$Mode = "BudgetOnly"
    )
    $vaultPath = Get-CentralVaultPath
    $result = @{}
    if (-not (Test-Path $vaultPath)) {
        return $result
    }

    $allowedByMode = @{
        "BudgetOnly" = @(
            "TMO_GLOBAL_MONTHLY_BUDGET_USD",
            "TMO_ACCOUNT_TOTAL_CEILING_USD",
            "TMO_BUDGET_WARN_CLOSE_PCT",
            "TMO_BUDGET_WARN_CLOSER_PCT",
            "TMO_BUDGET_HARD_STOP_PCT",
            "TMO_BUDGET_ALERT_EMAIL",
            "TMO_AUTO_DESTROY_ON_EXCEED"
        )
        "AwsAssumeRoleOnly" = @(
            "TMO_AWS_ADMIN_PROFILE",
            "TMO_AWS_ADMIN_ACCESS_KEY_ID",
            "TMO_AWS_ADMIN_SECRET_ACCESS_KEY"
        )
        "AzureRunnerOnly" = @(
            "TMO_AZURE_RUNNER_CLIENT_ID",
            "TMO_AZURE_RUNNER_CLIENT_SECRET",
            "TMO_AZURE_TENANT_ID",
            "TMO_AZURE_SUBSCRIPTION_ID"
        )
    }

    foreach ($line in Get-Content $vaultPath) {
        $trimmed = $line.Trim()
        if (-not $trimmed -or $trimmed.StartsWith("#")) { continue }
        $idx = $trimmed.IndexOf("=")
        if ($idx -le 0) { continue }
        $k = $trimmed.Substring(0, $idx).Trim()
        $v = $trimmed.Substring($idx + 1).Trim().Trim('"').Trim("'")
        if ($Mode -ne "AdminBootstrap" -and ($k -notin $allowedByMode[$Mode])) {
            continue
        }
        if ($v -ne "") {
            $result[$k] = $v
        }
    }
    return $result
}
