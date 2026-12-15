# 로그인된 qaagent의 화면 세션에서 프로그램을 띄운다. 노드의 C:\qa-test\task.ps1에 둔다.
# Systems Manager Run Command는 화면이 없는 서비스 세션에서 돌기 때문에, 거기서 바로 띄운 프로그램은
# 화면을 캡처하거나 입력을 넣지 못한다. 그래서 예약 작업을 등록하고 곧바로 실행해 화면 세션으로 넘긴다.
#   task.ps1 -Name qa-session -Exe <실행 파일> -Arguments "<인자>"
param([string]$Name,[string]$Exe,[string]$Arguments='',[string]$Wd='C:\qa-test\agent')
$p = New-ScheduledTaskPrincipal -UserId "$env:COMPUTERNAME\qaagent" -LogonType Interactive -RunLevel Highest
if ($Arguments) { $a = New-ScheduledTaskAction -Execute $Exe -Argument $Arguments -WorkingDirectory $Wd } else { $a = New-ScheduledTaskAction -Execute $Exe -WorkingDirectory $Wd }
Register-ScheduledTask -TaskName $Name -Action $a -Principal $p -Force | Out-Null
Start-ScheduledTask -TaskName $Name
