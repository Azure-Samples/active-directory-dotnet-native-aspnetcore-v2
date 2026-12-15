# No tenant, network calls, modules or credentials required.
. (Join-Path $PSScriptRoot 'Target.ps1')
$sha = 'a' * 40
$env:REVIEWED_SHA = $sha
$env:PR_NUMBER = '42'
$target = Get-LabTarget
$repo = $target.repository
$base = $target.base
function Invoke-RestMethod($Uri, $MaximumRedirection) {
    if ($Uri -cne "https://api.github.com/repos/$repo/pulls/42" -or $MaximumRedirection -ne 0) { throw 'Unexpected request' }
    return $script:pr
}
$pr = @{state='open';base=@{repo=@{full_name=$repo};ref=$base};head=@{repo=@{full_name=$repo};sha=$sha}}
function Assert-Equal($actual,$expected) { if ($actual -cne $expected) { throw "Expected $expected; got $actual" } }
function Assert-Denied([ScriptBlock]$operation) { try { & $operation } catch { return }; throw 'Unexpectedly accepted input' }
Assert-Equal (Get-LabOutcome 'Succeeded' 'Succeeded' 'Succeeded') 'success'
foreach ($result in 'Canceled','Skipped','Failed','SucceededWithIssues','') {
    $expected = if ($result -eq 'Failed') { 'failure' } else { 'error' }
    Assert-Equal (Get-LabOutcome 'Succeeded' 'Succeeded' $result) $expected
    Assert-Equal (Get-LabOutcome 'Succeeded' $result 'Succeeded') $expected
    Assert-Equal (Get-LabOutcome $result 'Succeeded' 'Succeeded') 'error'
}
$pr.head.sha = 'b' * 40
Assert-Equal (Get-LabOutcome 'Succeeded' 'Succeeded' 'Succeeded') 'error'
$pr.head.sha = $sha
$pr.head.repo.full_name = 'other/fork'
Assert-Denied { Assert-LabHead }
$pr.head.repo.full_name = $repo
$pr.base.ref = 'other'
Assert-Denied { Assert-LabHead }
$pr.base.ref = $base
$pr.state = 'closed'
Assert-Denied { Assert-LabHead }
$pr.state = 'open'
$env:REVIEWED_SHA = 'abcdef1'
Assert-Denied { Assert-LabHead }
$env:REVIEWED_SHA = $sha
$env:PR_NUMBER = '../commits'
Assert-Denied { Assert-LabHead }
Write-Host 'PASS: full SHA, same-repo open PR/base, stale head, fail-closed terminal outcomes.'
