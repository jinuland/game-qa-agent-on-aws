# QA 세션의 노드 쪽 절차. Step Functions가 Systems Manager Run Command로 부른다.
#   -Phase prepare : 화면 세션을 기다리고 해상도를 맞춘다 (환경 세팅)
#   -Phase run     : 로그인된 화면 세션에서 세션 실행기를 띄우고 큐가 빌 때까지 기다린다 (자동 QA)
# 끝에 원격 접속(RDP) 세션 수를 REMOTE_SESSIONS=n으로 찍는다. 사람이 접속해 있으면 노드를 끄지 않는다.
param([string]$SessionId, [string]$Phase = 'run', [int]$TimeoutMinutes = 100)
$ErrorActionPreference = 'Continue'
$py = 'C:\Program Files\Python312\pythonw.exe'

function Remote-Sessions {
    $n = 0
    foreach ($line in (quser 2>$null | Select-Object -Skip 1)) { if ($line -match 'rdp-tcp') { $n++ } }
    "REMOTE_SESSIONS=$n"
}

if ($Phase -eq 'prepare') {
    # 자동 로그인된 qaagent의 콘솔 세션이 뜰 때까지 기다린다.
    $ok = $false
    for ($i = 0; $i -lt 60; $i++) {
        if ((quser 2>$null) -match 'qaagent\s+console\s+\d+\s+Active') { $ok = $true; break }
        Start-Sleep 5
    }
    "console_session=$ok"
    if (-not $ok) { Remote-Sessions; exit 2 }
    Start-Sleep 10
    Start-ScheduledTask -TaskName qa-setres
    Start-Sleep 6
    "resolution: " + (Get-Content C:\qa-test\runs\setres.log -ErrorAction SilentlyContinue | Select-Object -Last 1)
    $gpu = (Get-CimInstance Win32_VideoController | Where-Object { $_.Name -match 'NVIDIA' } | Select-Object -First 1)
    "gpu: $($gpu.Name) $($gpu.CurrentHorizontalResolution)x$($gpu.CurrentVerticalResolution)"
    Remote-Sessions
    exit 0
}

$log = "C:\qa-test\runs\session-$SessionId.log"
$flag = "C:\qa-test\runs\session-$SessionId.done"
Remove-Item $flag -ErrorAction SilentlyContinue
& C:\qa-test\task.ps1 -Name qa-session -Exe $py -Arguments "C:\qa-test\agent\runner.py $log C:\qa-test\agent\session_runner.py $SessionId"
$deadline = (Get-Date).AddMinutes($TimeoutMinutes)
Start-Sleep 5
while ((Get-Date) -lt $deadline) {
    if (Test-Path $flag) { break }
    if (-not (Get-Process pythonw -ErrorAction SilentlyContinue)) { Start-Sleep 3; break }
    Start-Sleep 5
}
'--- log'
Get-Content $log -Encoding UTF8 -ErrorAction SilentlyContinue | Where-Object { $_ -match '^===|exit|Traceback|Error' } | Select-Object -Last 60
if (-not (Test-Path $flag)) { 'session runner did not finish'; Remote-Sessions; exit 3 }
Remote-Sessions
exit 0
