# 화면 해상도를 1600x900으로 맞추는 예약 작업 qa-setres를 등록한다. 노드에서 관리자 권한으로 한 번 실행한다.
# 해상도는 화면 세션 안에서 바꿔야 하므로 예약 작업으로 둔다. 세션을 시작할 때 node/session.ps1이
# Start-ScheduledTask -TaskName qa-setres로 부르고, 결과를 C:\qa-test\runs\setres.log에서 읽는다.
# 해상도가 달라지면 에이전트가 보는 화면 좌표가 어긋나므로 매 세션 같은 값으로 맞춘다.
New-Item -ItemType Directory -Force C:\qa-test\runs | Out-Null
$p = New-ScheduledTaskPrincipal -UserId "$env:COMPUTERNAME\qaagent" -LogonType Interactive -RunLevel Highest
$a = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument '-NoProfile -WindowStyle Hidden -Command "Set-DisplayResolution -Width 1600 -Height 900 -Force *> C:\qa-test\runs\setres.log"'
Register-ScheduledTask -TaskName qa-setres -Action $a -Principal $p -Force | Out-Null
'registered qa-setres'
