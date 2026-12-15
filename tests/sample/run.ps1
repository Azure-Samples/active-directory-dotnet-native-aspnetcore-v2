$ErrorActionPreference = 'Stop'
$root = (Get-Item $PSScriptRoot).Parent.Parent.FullName
$vswhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
$msbuild = & $vswhere -latest -products '*' -requires Microsoft.Component.MSBuild -find 'MSBuild\Current\Bin\amd64\MSBuild.exe' | Select-Object -First 1
$temp = if ($env:RUNNER_TEMP) { $env:RUNNER_TEMP } else { [IO.Path]::GetTempPath() }
$results = Join-Path $temp ("sample-results-" + [guid]::NewGuid())
New-Item $results -ItemType Directory | Out-Null
if ($env:GITHUB_ENV) { "SAMPLE_RESULTS=$results" >> $env:GITHUB_ENV }
$failed = @()
$scenarios = [ordered]@{
    ProtectedApi = '1. Desktop app calls Web API\Desktop-App-calls-Web-API.sln'
    GraphApi = '2. Web API now calls Microsoft Graph\Web-API-Calls-Graph.sln'
}
foreach ($scenario in $scenarios.Keys) {
    $report = [ordered]@{ scenario = $scenario; build = 'NOT RUN'; functional = 'NOT RUN'; tests = @() }
    $trx = Join-Path $results "$scenario.trx"
    try {
        if (-not $msbuild) { throw 'Visual Studio MSBuild with .NET desktop build tools is required.' }
        & $msbuild (Join-Path $root $scenarios[$scenario]) /restore /p:Configuration=Release /nologo /verbosity:minimal
        if ($LASTEXITCODE -ne 0) { throw "$scenario build failed: $LASTEXITCODE" }
        $report.build = 'PASS'
        $report.functional = 'FAIL'
        dotnet test (Join-Path $PSScriptRoot "$scenario\$scenario.Tests.csproj") --configuration Release --nologo --results-directory $results --logger "trx;LogFileName=$scenario.trx"
        $code = $LASTEXITCODE
        if (-not (Test-Path -LiteralPath $trx)) { throw "$scenario did not produce test results (exit $code)" }
        [xml]$xml = Get-Content -LiteralPath $trx -Raw
        $report.tests = @($xml.TestRun.Results.UnitTestResult | Where-Object { $_ } | ForEach-Object {
            [ordered]@{ name = $_.testName; outcome = $_.outcome }
        })
        if ($code -ne 0 -or $report.tests.Count -lt 6 -or @($report.tests | Where-Object { $_.outcome -ne 'Passed' }).Count) {
            throw "$scenario required tests failed, skipped or missing (exit $code, found $($report.tests.Count))"
        }
        $report.functional = 'PASS'
    } catch {
        if ($report.build -ne 'PASS') { $report.build = 'FAIL' }
        Write-Warning $_.Exception.Message
        $failed += $scenario
    } finally {
        $report | ConvertTo-Json -Depth 4 | Set-Content (Join-Path $results "$scenario.json")
        if (Test-Path -LiteralPath $trx) { Remove-Item -LiteralPath $trx }
    }
}
Write-Host "Sanitized sample results: $results"
if ($failed.Count) { throw "Required sample scenarios failed: $($failed -join ', ')" }
