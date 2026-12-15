param([Parameter(Mandatory)][ValidateSet('pending','success','failure','error')][string]$State, [int]$RepairRunId=0)
. (Join-Path $PSScriptRoot 'Target.ps1')
$target = Get-LabTarget
$api = "https://api.github.com/repos/$($target.repository)"
$context = 'maintenance/protected-live'
$runUrl = "$($env:SYSTEM_COLLECTIONURI)$($env:SYSTEM_TEAMPROJECTID)/_build/results?buildId=$($env:BUILD_BUILDID)"
$ErrorActionPreference = 'Stop'

# The separate reporter App has statuses:write on this one repository, not publication rights.
function ConvertTo-Base64Url([byte[]]$bytes) {
    [Convert]::ToBase64String($bytes).TrimEnd('=').Replace('+','-').Replace('/','_')
}
try {
    if ($env:STATUS_APP_ID -notmatch '^\d+$' -or $env:STATUS_INSTALLATION_ID -notmatch '^\d+$') { throw 'configuration' }
    $now = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
    $payload = @{ iss=$env:STATUS_APP_ID; iat=$now-60; exp=$now+300 } | ConvertTo-Json -Compress
    $utf8 = [Text.Encoding]::UTF8
    $unsigned = (ConvertTo-Base64Url $utf8.GetBytes('{"alg":"RS256","typ":"JWT"}')) + '.' + (ConvertTo-Base64Url $utf8.GetBytes($payload))
    $rsa = [Security.Cryptography.RSA]::Create()
    try {
        $rsa.ImportFromPem($utf8.GetString([Convert]::FromBase64String($env:STATUS_KEY_B64)))
        $sig = $rsa.SignData($utf8.GetBytes($unsigned), [Security.Cryptography.HashAlgorithmName]::SHA256, [Security.Cryptography.RSASignaturePadding]::Pkcs1)
    } finally { $rsa.Dispose() }
    $jwt = "$unsigned.$(ConvertTo-Base64Url $sig)"
    $token = Invoke-RestMethod -Method Post -Uri "https://api.github.com/app/installations/$env:STATUS_INSTALLATION_ID/access_tokens" -MaximumRedirection 0 `
        -Headers @{Authorization="Bearer $jwt"} -ContentType 'application/json' `
        -Body (@{repositories=@($target.repository.Split('/')[1]); permissions=@{statuses='write'}} | ConvertTo-Json)
    $headers = @{Authorization="Bearer $($token.token)"}
    $url = "$api/statuses/$env:REVIEWED_SHA"
    if ($RepairRunId) {
        if ($State -ne 'error' -or $RepairRunId -lt 1) { throw 'fail-only repair' }
        $original = Invoke-RestMethod -Uri "$($env:SYSTEM_COLLECTIONURI)$($env:SYSTEM_TEAMPROJECTID)/_apis/build/builds/${RepairRunId}?api-version=7.1" `
            -Headers @{Authorization="Bearer $env:ADO_READ_TOKEN"} -MaximumRedirection 0
        if ($original.definition.id -ne [int]$env:SYSTEM_DEFINITIONID -or $original.status -ne 'completed' -or
            $original.result -notin @('failed','canceled','partiallySucceeded') -or $original.sourceBranch -cne 'refs/heads/main') { throw 'invalid repair run' }
        $runUrl = "$($env:SYSTEM_COLLECTIONURI)$($env:SYSTEM_TEAMPROJECTID)/_build/results?buildId=$RepairRunId"
        $latest = Invoke-RestMethod -Uri "$api/commits/$env:REVIEWED_SHA/status" -Headers $headers -MaximumRedirection 0
        $pending = @($latest.statuses | Where-Object context -CEQ $context)
        if ($pending.Count -ne 1 -or $pending[0].state -ne 'pending' -or $pending[0].target_url -cne $runUrl) { throw 'not original pending status' }
    }
    $result = Invoke-RestMethod -Method Post -Uri $url -Headers $headers -MaximumRedirection 0 -ContentType 'application/json' `
        -Body (@{context=$context; state=$State; target_url=$runUrl; description="Azure Pipelines protected lab: $State"} | ConvertTo-Json)
    if ($result.state -cne $State -or $result.context -cne $context -or $result.target_url -cne $runUrl) { throw 'status response' }
    $latest = Invoke-RestMethod -Uri "$api/commits/$env:REVIEWED_SHA/status" -Headers $headers -MaximumRedirection 0
    $record = @($latest.statuses | Where-Object context -CEQ $context)
    if ($latest.sha -cne $env:REVIEWED_SHA -or $record.Count -ne 1 -or $record[0].id -ne $result.id) { throw 'readback' }
    Write-Host "Verified $context=$State for $env:REVIEWED_SHA."
} catch { throw 'Protected status integration failed. Check App scope, installation, target and GitHub availability.' }
