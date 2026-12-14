# Downloads the latest voice service (voice_service: camera sound -> PT model) from the GitHub release and unpacks it next to this script.
# Called by UpdaterVoice.bat. Does NOT touch voice_service\.venv or voice_service\model (uploaded PT models) or voice_service\data (recognized sounds): not in the zip.
# Retries transient network/5xx errors (e.g. 503) a few times, and goes through the system proxy.
# -ZipPath <file>: unpack a voice_service_v*.zip downloaded on another PC instead (when this machine
#   sees the release but cannot download it: the provider cuts release-assets.githubusercontent.com).
param([string]$ZipPath = '')
$ErrorActionPreference = 'Stop'
try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 } catch {}
$dir = $PSScriptRoot
$h = @{ 'User-Agent' = 'web_MVS-updatevoice' }
$repo = 'm228/web_MVS'

# honor the system proxy (same one the browser uses) for all web calls
try {
  $sysProxy = [System.Net.WebRequest]::GetSystemWebProxy()
  $sysProxy.Credentials = [System.Net.CredentialCache]::DefaultNetworkCredentials
  [System.Net.WebRequest]::DefaultWebProxy = $sysProxy
} catch {}

function Invoke-WithRetry([scriptblock]$Action, [int]$Tries = 3) {
  for ($i = 1; $i -le $Tries; $i++) {
    try { return & $Action }
    catch {
      if ($i -eq $Tries) { throw }
      Write-Host ("Attempt {0}/{1} failed: {2} - retrying in 5s..." -f $i, $Tries, $_.Exception.Message) -ForegroundColor Yellow
      Start-Sleep -Seconds 5
    }
  }
}

$core = Join-Path $dir 'update.ps1'
$shared = -not $ZipPath -and (Test-Path -LiteralPath $core) -and (Get-Command $core).Parameters.ContainsKey('DownloadService')
$tmp = $null
if ($ZipPath) {
  if (-not (Test-Path -LiteralPath $ZipPath)) { throw "Zip not found: $ZipPath" }
  $zip = (Resolve-Path -LiteralPath $ZipPath).Path
  Write-Host "=== Update Voice: unpacking local file $zip ===" -ForegroundColor Cyan
} elseif ($shared) {
  $tmp = Join-Path $env:TEMP ('maxvision-voice-' + [Guid]::NewGuid().ToString('N') + '.zip')
  & $core -NoElevate -Root $dir -DownloadService voice -ArchiveOut $tmp
  if ($LASTEXITCODE -ne 0) { throw 'Could not download the release archive' }
  $zip = $tmp
} else {
  Write-Host '=== Update Voice: fetching latest voice service from GitHub ===' -ForegroundColor Cyan
  $rel = Invoke-WithRetry { Invoke-RestMethod -Uri "https://api.github.com/repos/$repo/releases/latest" -Headers $h -UseBasicParsing }
  # partial releases: the current archive of this component may sit in an older release; components.json of the latest release says where (tag + asset)
  $asset = $null
  try {
    $ma = $rel.assets | Where-Object { $_.name -eq 'components.json' } | Select-Object -First 1
    if ($ma) {
      $txt = (Invoke-WithRetry { Invoke-WebRequest -Uri $ma.browser_download_url -Headers $h -UseBasicParsing }).Content
      if ($txt -is [byte[]]) { $txt = [System.Text.Encoding]::UTF8.GetString($txt) }
      $c = (([string]$txt).TrimStart([char]0xFEFF) | ConvertFrom-Json).components.voice
      if ($c -and $c.tag -and $c.asset) {
        $r2 = $rel
        if ([string]$rel.tag_name -ne [string]$c.tag) { $r2 = Invoke-WithRetry { Invoke-RestMethod -Uri "https://api.github.com/repos/$repo/releases/tags/$($c.tag)" -Headers $h -UseBasicParsing } }
        $asset = $r2.assets | Where-Object { $_.name -eq [string]$c.asset } | Select-Object -First 1
        if ($asset) { $rel = $r2 }
      }
    }
  } catch { Write-Host ('components.json not used, looking in the latest release: ' + $_.Exception.Message) -ForegroundColor Yellow }
  if (-not $asset) { $asset = $rel.assets | Where-Object { $_.name -like 'voice_service*.zip' } | Select-Object -First 1 }
  if (-not $asset) { throw 'No voice_service_*.zip asset in the latest release' }

  Write-Host ("Release: {0}  |  file: {1}  ({2:N1} KB)" -f $rel.tag_name, $asset.name, ($asset.size / 1KB))
  $tmp = Join-Path $env:TEMP 'voice_service_dl.zip'
  try { Invoke-WithRetry { Invoke-WebRequest -Uri $asset.browser_download_url -OutFile $tmp -Headers $h -UseBasicParsing } }
  catch {
    Write-Host 'Release found, but the file did not download (GitHub file host blocked from this machine?).' -ForegroundColor Yellow
    Write-Host ("Download it on another PC: {0}" -f $asset.browser_download_url) -ForegroundColor Yellow
    Write-Host ('then run here: UpdaterVoice.bat -ZipPath "<path to {0}>"' -f $asset.name) -ForegroundColor Yellow
    throw
  }
  $zip = $tmp
}

# a wrong zip (web_MVS / cv_service / motion_service / level_service) must not land in voice_service\
Add-Type -AssemblyName System.IO.Compression.FileSystem
$za = [System.IO.Compression.ZipFile]::OpenRead($zip)
try { $ok = @($za.Entries | Where-Object { $_.FullName -eq 'cls_model.py' }).Count -gt 0 } finally { $za.Dispose() }
if (-not $ok) { throw "$zip is not a voice_service zip (no cls_model.py inside)" }

$dest = Join-Path $dir 'voice_service'
New-Item -ItemType Directory -Force -Path $dest | Out-Null
Expand-Archive -LiteralPath $zip -DestinationPath $dest -Force
if ($tmp) { Remove-Item $tmp -Force }
Write-Host "Voice service unpacked to $dest" -ForegroundColor Green
