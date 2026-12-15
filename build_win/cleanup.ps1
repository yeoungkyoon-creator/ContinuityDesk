# Continuity 설치 전 정리: 예전 파이썬판·블루투스KVM·ContinuityDesk 를 끄고 지움 (연결 정보는 남김)
$ErrorActionPreference = 'SilentlyContinue'
$me = $PID
Get-CimInstance Win32_Process | Where-Object {
  $_.ProcessId -ne $me -and (
    $_.Name -eq 'Continuity.exe' -or
    ($_.Name -like 'python*' -and ($_.CommandLine -like '*Continuity*app.py*' -or $_.CommandLine -like '*btkvm*')) -or
    $_.Name -like 'ContinuityDesk*')
} | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
Start-Sleep -Milliseconds 1500

# ContinuityDesk 제거
foreach ($root in 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall',
                  'HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall',
                  'HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall') {
  Get-ChildItem $root | ForEach-Object {
    $p = Get-ItemProperty $_.PSPath
    if ($p.DisplayName -like '*ContinuityDesk*') {
      $u = $p.QuietUninstallString; if (-not $u) { $u = $p.UninstallString + ' /S' }
      if ($u) { Start-Process -FilePath 'cmd.exe' -ArgumentList '/c', $u -Wait -WindowStyle Hidden }
    }
  }
}
$local = $env:LOCALAPPDATA
Remove-Item -Recurse -Force "$local\Programs\ContinuityDesk", "$local\continuitydesk-updater", "$env:APPDATA\ContinuityDesk"

# 예전 파이썬판 Continuity·블루투스KVM 폴더
Remove-Item -Recurse -Force "$env:USERPROFILE\Continuity"
$dl = Join-Path $env:USERPROFILE 'Downloads'
foreach ($n in '서피스_블루투스KVM', 'btkvm') { Remove-Item -Recurse -Force (Join-Path $dl $n) }
Remove-Item -Recurse -Force "$env:TEMP\cn"

# 예전 바로가기
$dirs = @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'),
          [Environment]::GetFolderPath('Startup'), "$env:PUBLIC\Desktop")
foreach ($d in $dirs) {
  Get-ChildItem $d -Filter *.lnk | Where-Object {
    $_.BaseName -like 'Continuity*' -or $_.BaseName -like '블루투스KVM*' -or $_.BaseName -like 'MAC Continuity*' -or $_.BaseName -like 'btkvm*'
  } | Remove-Item -Force
  Remove-Item -Recurse -Force (Join-Path $d 'ContinuityDesk')
}

# 예전 자동 실행 등록
$run = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
(Get-ItemProperty $run).PSObject.Properties | Where-Object {
  $_.Name -notlike 'PS*' -and ("$($_.Name) $($_.Value)" -match '(?i)continuity|btkvm|블루투스KVM')
} | ForEach-Object { Remove-ItemProperty -Path $run -Name $_.Name }
exit 0
