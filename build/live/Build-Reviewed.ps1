. (Join-Path $PSScriptRoot 'Target.ps1')
Assert-LabHead
$target = Get-LabTarget
$candidate = Join-Path $env:PIPELINE_WORKSPACE candidate
git init --quiet $candidate
if ($LASTEXITCODE) { throw 'git init failed' }
git -C $candidate -c credential.helper= fetch --quiet --depth=1 "https://github.com/$($target.repository).git" "refs/pull/$env:PR_NUMBER/head"
if ($LASTEXITCODE -or (git -C $candidate rev-parse FETCH_HEAD) -cne $env:REVIEWED_SHA) { throw 'Fetch failed or PR moved.' }
git -C $candidate checkout --quiet --detach $env:REVIEWED_SHA
if ($LASTEXITCODE -or (git -C $candidate rev-parse HEAD) -cne $env:REVIEWED_SHA) { throw 'Reviewed checkout mismatch.' }
$chapters = @('1. Desktop app calls Web API','2. Web API now calls Microsoft Graph')
Push-Location $candidate
try {
    for ($i=0; $i -lt $chapters.Count; $i++) {
        $project = Join-Path $chapters[$i] 'TodoListService\TodoListService.csproj'
        $output = Join-Path $env:BUILD_ARTIFACTSTAGINGDIRECTORY "services\$($i+1)"
        dotnet publish $project -c Release -f net9.0 --output $output --nologo
        if ($LASTEXITCODE) { throw "Chapter $($i+1) publish failed." }
    }
} finally { Pop-Location }
