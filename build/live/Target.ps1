$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

function Get-LabTarget {
    $target = Get-Content -Raw -LiteralPath (Join-Path $PSScriptRoot 'target.json') | ConvertFrom-Json
    if ($target.repository -cnotmatch '^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$' -or
        $target.base -cnotmatch '^[A-Za-z0-9._-]+$' -or
        $env:REVIEWED_SHA -cnotmatch '^[0-9a-f]{40}$' -or $env:PR_NUMBER -cnotmatch '^[1-9][0-9]{0,8}$') {
        throw 'Invalid protected target, PR number or full lowercase reviewed SHA.'
    }
    return $target
}

function Assert-LabHead {
    $target = Get-LabTarget
    $pr = Invoke-RestMethod -Uri "https://api.github.com/repos/$($target.repository)/pulls/$env:PR_NUMBER" -MaximumRedirection 0
    if ($pr.state -ne 'open' -or $pr.base.repo.full_name -ne $target.repository -or
        $pr.base.ref -cne $target.base -or $pr.head.repo.full_name -ne $target.repository -or
        $pr.head.sha -cne $env:REVIEWED_SHA) {
        throw 'Not the current head of an open same-repository PR against the protected target.'
    }

}

function Get-LabOutcome([string]$pending, [string]$package, [string]$live) {
    if ($pending -ceq 'Succeeded' -and $package -ceq 'Succeeded' -and $live -ceq 'Succeeded') {
        try { Assert-LabHead; return 'success' } catch { return 'error' }
    }
    if ('Failed' -cin @($package,$live)) { return 'failure' }
    return 'error'
}
