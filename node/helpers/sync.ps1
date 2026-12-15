# 노드와 S3 버킷 사이에서 파일을 옮긴다. 노드의 C:\qa-test\sync.ps1에 둔다.
#   -Mode down            : 버킷의 agent/를 C:\qa-test\agent로 받는다 (세션을 시작할 때 Step Functions가 부른다)
#   -Mode up -Path <폴더> : 실행 결과 폴더를 버킷의 runs/<폴더 이름>/으로 올린다
# 버킷 이름은 node/session_runner.py와 같은 규칙(qa-windows-gpu-test-<계정>-apne2)으로 만든다.
# 인스턴스 역할의 임시 자격 증명을 인스턴스 메타데이터(IMDSv2)에서 받아 S3 명령에 직접 넘긴다.
param([string]$Mode='down',[string]$Path='')
$ProgressPreference='SilentlyContinue'
$h=@{'X-aws-ec2-metadata-token'=(Invoke-RestMethod -Method PUT -Uri http://169.254.169.254/latest/api/token -Headers @{'X-aws-ec2-metadata-token-ttl-seconds'='600'})}
$doc=Invoke-RestMethod -Uri http://169.254.169.254/latest/dynamic/instance-identity/document -Headers $h
if ($doc -is [string]) { $doc = $doc | ConvertFrom-Json }
$role=(Invoke-RestMethod -Uri http://169.254.169.254/latest/meta-data/iam/security-credentials/ -Headers $h).Trim()
$c=Invoke-RestMethod -Uri ("http://169.254.169.254/latest/meta-data/iam/security-credentials/" + $role) -Headers $h
if ($c -is [string]) { $c = $c | ConvertFrom-Json }
$cr=@{AccessKey=$c.AccessKeyId;SecretKey=$c.SecretAccessKey;SessionToken=$c.Token;Region=$doc.region}
$b="qa-windows-gpu-test-$($doc.accountId)-apne2"
if ($Mode -eq 'down') { Read-S3Object -BucketName $b -KeyPrefix 'agent' -Folder 'C:\qa-test\agent' @cr | Out-Null; 'synced down' }
else { Write-S3Object -BucketName $b -Folder $Path -KeyPrefix ('runs/' + (Split-Path $Path -Leaf)) -Recurse @cr; 'uploaded ' + $Path }
