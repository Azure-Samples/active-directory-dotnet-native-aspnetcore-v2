param([Parameter(Mandatory)][string]$Services, [Parameter(Mandatory)][string]$Results)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
. (Join-Path $PSScriptRoot 'Target.ps1')
$null = New-Item -ItemType Directory -Force $Results
$cases = @('chapter1.delegated-todo', 'chapter2.delegated-graph-obo')
$failures = 0

function Assert-LabToken {
    foreach ($id in @($env:LAB_TENANT_ID,$env:LAB_API_ID,$env:LAB_CLIENT_ID,$env:LAB_USER_ID)) {
        if ([string]::IsNullOrWhiteSpace($id) -or $id -notmatch '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$') { throw 'configuration' }
    }
    $segments = $env:LAB_ACCESS_TOKEN.Split('.')
    if ($segments.Count -ne 3) { throw 'configuration' }
    $data = $segments[1].Replace('-','+').Replace('_','/')
    $claims = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($data.PadRight([int]([Math]::Ceiling($data.Length / 4)*4),'='))) | ConvertFrom-Json -AsHashtable
    # Sanity-check the operator's token selection. The sample independently authenticates the signed token.
    if ($claims.tid -ne $env:LAB_TENANT_ID -or $claims.oid -ne $env:LAB_USER_ID -or
        ($claims['azp'] ?? $claims['appid']) -ne $env:LAB_CLIENT_ID -or
        $claims.aud -notin @($env:LAB_API_ID,"api://$env:LAB_API_ID") -or
        $claims.scp -csplit ' ' -cnotcontains 'access_as_user' -or
        $claims.exp -lt [DateTimeOffset]::UtcNow.AddMinutes(2).ToUnixTimeSeconds()) { throw 'configuration' }
}

for ($chapter = 1; $chapter -le 2; $chapter++) {
    $name = $cases[$chapter-1]
    $phase = 'protected target and input checks'
    $failed = 0
    $proc = $null
    $client = $null
    try {
        Assert-LabHead
        Assert-LabToken
        if ($chapter -eq 2 -and ([string]::IsNullOrWhiteSpace($env:LAB_API_SECRET) -or $env:LAB_USER_UPN -notmatch '^\S+@\S+$')) { throw 'configuration' }
        $dir = (Resolve-Path (Join-Path $Services "$chapter")).Path
        $phase = 'API process startup'
        $probe = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback, 0)
        $probe.Start()
        try { $port = $probe.LocalEndpoint.Port } finally { $probe.Stop() }
        $base = "http://127.0.0.1:$port"
        $start = [Diagnostics.ProcessStartInfo]::new((Get-Command dotnet.exe).Source)
        $start.WorkingDirectory = $dir
        $start.ArgumentList.Add((Join-Path $dir 'TodoListService.dll'))
        $start.UseShellExecute = $false
        $start.RedirectStandardOutput = $true
        $start.RedirectStandardError = $true
        $start.Environment.Clear()
        foreach ($k in @('SystemRoot','TEMP','TMP','PATH','ProgramFiles','ProgramFiles(x86)','USERPROFILE','LOCALAPPDATA','DOTNET_ROOT')) {
            $v = [Environment]::GetEnvironmentVariable($k)
            if ($v) { $start.Environment[$k] = $v }
        }
        $start.Environment['ASPNETCORE_ENVIRONMENT'] = 'Production'
        $start.Environment['Kestrel__Endpoints__Http__Url'] = $base
        $start.Environment['AzureAd__Instance'] = 'https://login.microsoftonline.com/'
        $start.Environment['AzureAd__TenantId'] = $env:LAB_TENANT_ID
        $start.Environment['AzureAd__ClientId'] = $env:LAB_API_ID
        if ($chapter -eq 2) {
            $start.Environment['AzureAd__ClientSecret'] = $env:LAB_API_SECRET
            $start.Environment['DownstreamApi__BaseUrl'] = 'https://graph.microsoft.com/v1.0'
            $start.Environment['DownstreamApi__Scopes'] = 'User.Read'
        }
        $proc = [Diagnostics.Process]::Start($start)
        $proc.BeginOutputReadLine()
        $proc.BeginErrorReadLine()
        $handler = [Net.Http.HttpClientHandler]::new()
        $handler.UseProxy = $false
        $handler.AllowAutoRedirect = $false
        $client = [Net.Http.HttpClient]::new($handler)
        $client.Timeout = [TimeSpan]::FromSeconds(45)
        $url = "$base/api/TodoList"
        $phase = 'anonymous GET must return 401'
        $ready = $false
        for ($attempt=0; $attempt -lt 40 -and !$proc.HasExited; $attempt++) {
            try {
                $response = $client.GetAsync($url).GetAwaiter().GetResult()
                try { $ready = [int]$response.StatusCode -eq 401 } finally { $response.Dispose() }
                break
            } catch { Start-Sleep -Milliseconds 500 }
        }
        if (!$ready -or $proc.HasExited -or !(Get-NetTCPConnection -LocalAddress 127.0.0.1 -LocalPort $port -State Listen -OwningProcess $proc.Id -ErrorAction SilentlyContinue)) { throw 'not ready' }
        $phase = 'delegated POST'
        $client.DefaultRequestHeaders.Authorization = [Net.Http.Headers.AuthenticationHeaderValue]::new('Bearer',$env:LAB_ACCESS_TOKEN)
        $title = "lab-$([Guid]::NewGuid().ToString('N'))"
        $body = [Net.Http.StringContent]::new((@{title=$title} | ConvertTo-Json),[Text.Encoding]::UTF8,'application/json')
        $response = $client.PostAsync($url,$body).GetAwaiter().GetResult()
        try { if (!$response.IsSuccessStatusCode) { throw 'post' } } finally { $response.Dispose(); $body.Dispose() }
        $phase = 'authenticated readback and exact title assertion'
        $items = $client.GetStringAsync($url).GetAwaiter().GetResult() | ConvertFrom-Json
        $expected = if ($chapter -eq 2) { "$title ($env:LAB_USER_UPN)" } else { $title }
        if (@($items | Where-Object { $_.title -ceq $expected }).Count -ne 1) { throw 'result' }
    } catch {
        $failed = 1
        $failures++
        Write-Warning "$name failed at: $phase."
    } finally {
        if ($client) { $client.Dispose() }
        if ($proc) { try { if (!$proc.HasExited) { $proc.Kill($true); $proc.WaitForExit() } } finally { $proc.Dispose() } }
        $detail = if ($failed) { "<failure message=`"$phase`"/>" } else { '' }
        "<testsuite name=`"protected-live`" tests=`"1`" failures=`"$failed`"><testcase name=`"$name`">$detail</testcase></testsuite>" |
            Set-Content -LiteralPath (Join-Path $Results "$name.xml") -Encoding utf8
    }
}
if ($failures -or @(Get-ChildItem -LiteralPath $Results -Filter '*.xml').Count -ne $cases.Count) { throw 'Required live scenarios failed or missing.' }
