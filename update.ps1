# Обновление MaxVision одним запуском (update.bat): показывает установленную и последнюю версию, останавливает приложение,
# заменяет файлы, запускает его снова и ждёт, пока оно поднимется. Если новая версия не поднялась — откатывает старую.
# Данные (dataset\, Videos\, rtsp_cameras.json, cv_history\, cv_results\, plate_config.json) не трогает: заменяются только
# MaxVision.exe (и его копия web_MVS.exe), _internal\ и файлы из архива (run.bat, UpdaterCV...). Работает и как первичная установка.
#
# Параметры (обычно не нужны):
#   -ZipPath <файл>   готовый архив web_MVS_v*.zip вместо скачивания (когда GitHub недоступен: скачали на другой машине)
#   -Force            переустановить, даже если версия уже последняя
#   -NoRestart        не запускать приложение после обновления
#   -Repo <владелец/репозиторий>  откуда брать релизы (по умолчанию m228/web_MVS)
#   -Port <порт>      порт приложения для проверки запуска (по умолчанию 8000)
#   -Root <папка>     папка установки (по умолчанию — рядом со скриптом)
#   -NoElevate        не запрашивать права администратора (для проверок)
#   -Components <список>  что обновлять: main (основное приложение), cv (CV микроскопа), video (видео-ролик), motion (CV RTSP / движение), level (уровень жидкости / YOLO), voice (звуки камеры / PT-модель),
#                     через запятую или all. Без параметра — меню с выбором (прошлый выбор помнится в update_choice.json)
#   -ZipDir <папка>   папка с готовыми архивами релиза (web_MVS_v*.zip, cv_service_v*.zip, ...) вместо скачивания
#   -Yes              подтвердить тяжёлую первую установку (CV микроскопа или уровень: torch, несколько ГБ) без вопроса
#   -NoMenu           меню не показывать (без -Components обновляется только основное приложение, как раньше)
#   -NoBrowser        запускать приложение с --no-open: страницу в браузере оно не открывает (её перезагружает вкладка, с которой нажали «обновить»)
#   -StableSec <с>    сколько секунд следить за приложением после того, как оно ответило (по умолчанию 45): упало или зависло —
#                     перезапуск, второй раз не вышло — откат прежней версии; 0 — не следить
#   -PythonInstaller <файл>  готовый установщик Python (python-3.12.*-amd64.exe) вместо скачивания с python.org (когда с завода python.org недоступен).
#                     Python нужен только дополнениям (cv, video, motion): первая установка дополнения сама найдёт или поставит Python 3.12.
#   -NoPython         не искать и не ставить Python (для проверок: setup.bat запускается как есть)
[CmdletBinding()]
param(
    [string]$Root = '',
    [string]$ZipPath = '',
    [ValidatePattern('^[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+$')][string]$Repo = 'm228/web_MVS',
    [int]$Port = 8000,
    [switch]$Force,
    [switch]$NoRestart,
    [switch]$NoElevate,
    [switch]$Elevated,
    [string]$Components = '',
    [string]$ZipDir = '',
    [switch]$Yes,
    [switch]$NoMenu,
    [switch]$NoBrowser,
    [int]$StableSec = 45,
    [string]$PythonInstaller = '',
    [switch]$NoPython,
    [ValidateSet('cv','level','motion','video','voice')][string]$DownloadService,
    [string]$ArchiveOut
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'   # без полосы прогресса: в Windows PowerShell 5.1 она сильно тормозит скачивание
try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 } catch {}   # GitHub требует TLS 1.2
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}

$repo = $Repo
# папка установки: $PSScriptRoot в значении параметра при запуске через -File пуст (PowerShell 5.1), поэтому берём здесь
if ([string]::IsNullOrWhiteSpace($Root)) {
    if ($PSScriptRoot) { $Root = $PSScriptRoot }
    elseif ($PSCommandPath) { $Root = Split-Path -Parent $PSCommandPath }
    elseif ($MyInvocation.MyCommand.Path) { $Root = Split-Path -Parent $MyInvocation.MyCommand.Path }
    else { $Root = (Get-Location).Path }
}
$Root = (Resolve-Path -LiteralPath $Root).Path
$logFile = Join-Path $Root 'update.log'
$script:exitCode = 0

function Log([string]$msg, [string]$color = '') {
    $line = "[update] $msg"
    if ($color) { Write-Host $line -ForegroundColor $color } else { Write-Host $line }
    try { ("{0} {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $msg) | Out-File -FilePath $logFile -Append -Encoding utf8 } catch {}
}

# ---------- права администратора: exe требует их, а остановить запущенный exe можно только от админа ----------
function Test-Admin {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    return ([Security.Principal.WindowsPrincipal]$id).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}
if (-not $DownloadService -and -not $NoElevate -and -not (Test-Admin)) {
    Write-Host '[update] Нужны права администратора — запрашиваю (подтвердите окно Windows)...'
    $argList = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$PSCommandPath`"", '-Elevated', '-Root', "`"$Root`"", '-Port', $Port)
    if ($PSBoundParameters.ContainsKey('Repo')) { $argList += @('-Repo', $Repo) }
    if ($ZipPath) { $argList += @('-ZipPath', "`"$ZipPath`"") }
    if ($Force) { $argList += '-Force' }
    if ($NoRestart) { $argList += '-NoRestart' }
    if ($Components) { $argList += @('-Components', "$Components") }
    if ($ZipDir) { $argList += @('-ZipDir', "`"$ZipDir`"") }
    if ($Yes) { $argList += '-Yes' }
    if ($NoMenu) { $argList += '-NoMenu' }
    if ($NoBrowser) { $argList += '-NoBrowser' }
    if ($PythonInstaller) { $argList += @('-PythonInstaller', "`"$PythonInstaller`"") }
    if ($NoPython) { $argList += '-NoPython' }
    try {
        $p = Start-Process -FilePath 'powershell.exe' -ArgumentList $argList -Verb RunAs -Wait -PassThru
        exit $p.ExitCode
    } catch {
        Write-Host '[update] ОШИБКА: права администратора не получены. Запустите update.bat «от имени администратора».' -ForegroundColor Red
        exit 1
    }
}

# ---------- версии ----------
function Test-VersionString([string]$v) { return ($v -match '^\d+(\.\d+){1,3}$') }

function Get-LocalJson([string]$url, [int]$timeoutMs = 3000) {
    # мимо системного прокси (он ломает запросы к 127.0.0.1) и с жёстким таймаутом
    $r = [System.Net.HttpWebRequest]::Create($url)
    $r.Proxy = $null
    $r.Timeout = $timeoutMs
    $r.ReadWriteTimeout = $timeoutMs
    $resp = $r.GetResponse()
    try {
        $sr = New-Object System.IO.StreamReader($resp.GetResponseStream())
        return ($sr.ReadToEnd() | ConvertFrom-Json)
    } finally { $resp.Close() }
}

function Get-InstalledVersion([string]$root) {
    # 1) файл VERSION установленной версии; 2) запущенное приложение; не вышло — NaN
    foreach ($rel in @('_internal\VERSION', 'VERSION')) {
        $f = Join-Path $root $rel
        if (Test-Path -LiteralPath $f) {
            try {
                $v = ((Get-Content -LiteralPath $f -Raw -ErrorAction Stop) -as [string]).Trim().TrimStart('v', 'V')
                if (Test-VersionString $v) { return $v }
            } catch {}
        }
    }
    try {
        $v = [string](Get-LocalJson "http://127.0.0.1:$Port/api/debug/info").version
        if (Test-VersionString $v) { return $v }
    } catch {}
    return 'NaN'
}

# ---------- сеть: системный прокси (как в браузере) и повторы ----------
try {
    $sysProxy = [System.Net.WebRequest]::GetSystemWebProxy()
    $sysProxy.Credentials = [System.Net.CredentialCache]::DefaultNetworkCredentials
    [System.Net.WebRequest]::DefaultWebProxy = $sysProxy
} catch {}

# sha256 из метаданных релиза GitHub ('sha256:<hex>'); пусто — у релиза нет дайджеста, проверяется только размер
function Get-AssetSha($asset) {
    $d = [string]$asset.digest
    if ($d -match '^sha256:([0-9a-f]{64})$') { return $Matches[1].ToLowerInvariant() }
    return ''
}

# недокачанные архивы (*.part) лежат тут и переживают обрывы и перезапуск апдейтера: слабый интернет докачивается по частям
$script:DlDir = Join-Path $Root '.update_dl'

function Invoke-WithRetry([scriptblock]$Action, [int]$Tries = 3) {
    for ($i = 1; $i -le $Tries; $i++) {
        try { return & $Action }
        catch {
            if ($i -eq $Tries) { throw }
            Log ("попытка {0}/{1} не удалась: {2} — повтор через 5 с" -f $i, $Tries, $_.Exception.Message) 'Yellow'
            Start-Sleep -Seconds 5
        }
    }
}

function Receive-Part([string]$url, [string]$part, [int64]$size, [int]$logEverySec, [int]$stallSec, [string]$ifRange = '', [datetime]$deadline = [datetime]::MaxValue) {
    # Одна попытка скачивания: дописывает $part с того места, где он оборвался (HTTP Range). Ответ без Range (200) — пишем с начала.
    # Оборвалась связь — исключение, но всё, что успело прийти, остаётся в $part: следующая попытка продолжит оттуда.
    $have = 0
    if (Test-Path -LiteralPath $part) { $have = (Get-Item -LiteralPath $part).Length }
    $req = [System.Net.HttpWebRequest]::Create($url)
    $req.UserAgent = 'web_MVS-update'
    $req.Proxy = [System.Net.WebRequest]::DefaultWebProxy
    $req.Timeout = 60000                                  # ждать ответ сервера
    $req.ReadWriteTimeout = $stallSec * 1000              # «повисшая» связь без обрыва: чтение оборвётся, и попытка начнётся снова
    if ($have -gt 0) {
        $req.AddRange([int64]$have)
        if ($ifRange) { $req.Headers['If-Range'] = $ifRange }
    }
    try { $resp = $req.GetResponse() }
    catch [System.Net.WebException] {
        $r = $_.Exception.Response
        if ($r -and [int]$r.StatusCode -eq 416) {          # файл на сервере не такой, как наш обрывок
            Remove-Item -LiteralPath $part -Force -ErrorAction SilentlyContinue
            throw 'сервер не принял докачку (416) — начну заново'
        }
        throw
    }
    try {
        if ($ifRange -and [string]$resp.Headers['ETag'] -cne $ifRange) { throw 'Изменился ETag архива' }
        if ($have -gt 0) {
            $cr = [string]$resp.Headers['Content-Range']
            if ([int]$resp.StatusCode -eq 206 -and ($cr -notmatch ('^bytes ' + $have + '-[0-9]+/([0-9]+)$') -or ($size -gt 0 -and [int64]$Matches[1] -ne $size))) { throw 'неверный диапазон ответа сервера' }
            if ([int]$resp.StatusCode -ne 206) { $have = 0 }   # сервер не умеет докачку — пишем с начала
            else { Log ("докачиваю с {0:N1} МБ" -f ($have / 1MB)) }
        }
        $mode = [System.IO.FileMode]::Create
        if ($have -gt 0) { $mode = [System.IO.FileMode]::Append }
        $fs = New-Object System.IO.FileStream($part, $mode, [System.IO.FileAccess]::Write, [System.IO.FileShare]::Read)
        $in = $resp.GetResponseStream()
        try {
            $buf = New-Object byte[] 262144
            $total = $have; $lastLog = Get-Date
            while (($n = $in.Read($buf, 0, $buf.Length)) -gt 0) {
                if ([datetime]::UtcNow -gt $deadline) { throw 'Истекло время загрузки архива' }
                if ($size -gt 0 -and $n -gt ($size - $total)) {
                    $fs.SetLength($have)
                    throw 'Сервер прислал больше объявленного размера архива'
                }
                $fs.Write($buf, 0, $n); $total += $n
                if (((Get-Date) - $lastLog).TotalSeconds -ge $logEverySec) {
                    $lastLog = Get-Date
                    if ($size -gt 0) { Log ("скачано {0:N1} из {1:N1} МБ" -f ($total / 1MB), ($size / 1MB)) } else { Log ("скачано {0:N1} МБ" -f ($total / 1MB)) }
                }
            }
        } finally { $in.Close(); $fs.Close() }
    } finally { $resp.Close() }
}

function Save-Download([string]$url, [string]$out, [int64]$size = 0, [string]$sha256 = '', [int]$logEverySec = 10, [int]$stallSec = 60, [int]$maxIdle = 15, [int]$maxPauseSec = 60, [string]$identity = '', [bool]$allowResume = $true, [string]$ifRange = '', [datetime]$deadline = [datetime]::MaxValue) {
    # Скачивание с докачкой для слабого интернета. Недокачанный файл лежит в $script:DlDir как *.part и переживает обрывы, повторы и
    # даже новый запуск апдейтера: каждая попытка продолжает с места обрыва. Попытки, в которых хоть что-то пришло, не считаются:
    # сдаёмся только после $maxIdle подряд без единого байта (паузы 5, 10, 20, 40, 60... с). Размер и sha256 сверяются в конце;
    # не сошлась сумма — один раз качаем заново с нуля.
    New-Item -ItemType Directory -Force -Path $script:DlDir | Out-Null
    $leaf = if ($identity) { $identity } else { Split-Path -Leaf $out }
    $part = Join-Path $script:DlDir ($leaf + '.part')
    $lockPath = $part + '.lock'
    $lock = [IO.File]::Open($lockPath, 'OpenOrCreate', 'Write', 'None')
    try {
        $idle = 0; $fresh = $false
        while ($true) {
            if ([datetime]::UtcNow -gt $deadline) { throw 'Истекло время загрузки архива' }
            if (-not $allowResume) { Remove-Item -LiteralPath $part -Force -ErrorAction SilentlyContinue }
            $have = 0
            if (Test-Path -LiteralPath $part) { $have = (Get-Item -LiteralPath $part).Length }
            if ($size -gt 0 -and $have -gt $size) { Remove-Item -LiteralPath $part -Force; $have = 0 }
            $err = ''
            if ($size -le 0 -or $have -lt $size) {
                try { Receive-Part $url $part $size $logEverySec $stallSec $ifRange $deadline } catch { $err = $_.Exception.Message }
            }
            $now = 0
            if (Test-Path -LiteralPath $part) { $now = (Get-Item -LiteralPath $part).Length }
            $complete = if ($size -gt 0) { $now -eq $size } else { -not $err -and $now -gt 0 }
            if ($complete) {
                if ($sha256) {
                    $actual = (Get-FileHash -LiteralPath $part -Algorithm SHA256).Hash.ToLower()
                    if ($actual -ne $sha256.ToLower()) {
                        Remove-Item -LiteralPath $part -Force -ErrorAction SilentlyContinue
                        if ($fresh) { throw 'контрольная сумма архива не совпала — скачивание повреждено' }
                        $fresh = $true
                        Log 'контрольная сумма не совпала — качаю заново с нуля' 'Yellow'
                        continue
                    }
                    Log 'контрольная сумма подтверждена' 'Green'
                }
                Move-Item -LiteralPath $part -Destination $out -Force
                return
            }
            if ($allowResume -and $now -gt $have) { $idle = 0 } else { $idle++ }
            $szText = ''
            if ($size -gt 0) { $szText = " из {0:N1}" -f ($size / 1MB) }
            if ($idle -ge $maxIdle) {
                if (-not $allowResume) { throw "Не удалось получить архив целиком: $err" }
                throw ("не удалось докачать: {0} попыток подряд без данных ({1}). Скачано {2:N1}{3} МБ сохранено в {4} — следующий запуск продолжит" -f $idle, $err, ($now / 1MB), $szText, $script:DlDir)
            }
            $pause = [Math]::Min($maxPauseSec, 5 * [Math]::Pow(2, [Math]::Max(0, $idle - 1)))
            if (-not $err) { $err = 'соединение закрыто раньше времени' }
            if ($allowResume) {
                Log ("связь оборвалась: {0} — скачано {1:N1}{2} МБ, продолжу с этого места через {3} с" -f $err, ($now / 1MB), $szText, $pause) 'Yellow'
            } else { Log "Архив не получен целиком: $err — повторю загрузку через $pause с" 'Yellow' }
            Start-Sleep -Seconds $pause
        }
    } finally {
        if (-not $allowResume) { Remove-Item -LiteralPath $part -Force -ErrorAction SilentlyContinue }
        $lock.Dispose()
        Remove-Item -LiteralPath $lockPath -Force -ErrorAction SilentlyContinue
        try { [IO.Directory]::Delete($script:DlDir) } catch {} # только если каталог уже пуст
    }
}

# ---------- запуск и остановка приложения ----------
# MaxVision.exe — основное имя, web_MVS.exe — прежнее (копия лежит в каждом архиве). Приложение может работать под любым.
$ExeNames = @('MaxVision.exe', 'web_MVS.exe')

function Get-AppExe([string]$root) {
    foreach ($n in $ExeNames) { $f = Join-Path $root $n; if (Test-Path -LiteralPath $f) { return $f } }
    return $null
}

function Get-AppProcess {
    $paths = @($ExeNames | ForEach-Object { Join-Path $Root $_ })
    Get-Process -Name 'MaxVision','web_MVS' -ErrorAction SilentlyContinue |
        Where-Object { $_.Path -and $_.Path -iin $paths }
}

function Stop-App {
    $procs = @(Get-AppProcess)
    if ($procs.Count -eq 0) { Log 'приложение не запущено'; return }
    Log ("останавливаю приложение (процессов: {0})..." -f $procs.Count)
    $procs | Stop-Process -Force -ErrorAction SilentlyContinue
    for ($i = 0; $i -lt 40; $i++) {                      # до 20 с ждём, пока процесс исчезнет и освободит файлы
        if (@(Get-AppProcess).Count -eq 0) { Start-Sleep -Milliseconds 500; Log 'приложение остановлено'; return }
        Start-Sleep -Milliseconds 500
    }
    throw 'приложение не остановилось за 20 секунд'
}

function Write-CrashDiag([string]$root, [datetime]$since, $proc) {
    # Что известно о сбое приложения: код выхода, хвост его журнала (logs\app.log) и запись Windows об аварийном завершении.
    # Раньше текст ошибки оставался только в окне консоли приложения и исчезал вместе с ним.
    try { if ($proc -and $proc.HasExited) { Log ("код выхода процесса: {0} (0x{1:X})" -f $proc.ExitCode, $proc.ExitCode) 'Yellow' } } catch {}
    $tail = @()
    $f = Join-Path $root 'logs\app.log'
    if (Test-Path -LiteralPath $f) { try { $tail = @(Get-Content -LiteralPath $f -Tail 12 -Encoding UTF8 -ErrorAction Stop) } catch {} }
    if ($tail.Count -gt 0) {
        Log 'последние строки журнала приложения (logs\app.log):' 'Yellow'
        foreach ($l in $tail) { Log ('    ' + $l) }
    } else { Log 'журнала приложения (logs\app.log) нет — приложение ничего не успело записать или это версия без журнала' 'Yellow' }
    try {
        $ev = Get-WinEvent -FilterHashtable @{ LogName = 'Application'; ProviderName = 'Application Error'; StartTime = $since } -MaxEvents 10 -ErrorAction Stop |
            Where-Object { $_.Message -match 'web_MVS|MaxVision' } | Select-Object -First 1
        if ($ev) { Log ('запись Windows о падении: ' + ((($ev.Message -split "`r?`n") | Select-Object -First 4) -join ' | ')) 'Yellow' }
    } catch {}
}

function Test-AppCrashed([string]$root, [datetime]$since) {
    # С версии со сторожем упавшее приложение поднимается само и процесс exe не исчезает — о вылете говорит отметка отчёта.
    $m = Join-Path $root 'logs\crashes\last_crash.txt'
    try { return ((Test-Path -LiteralPath $m) -and ((Get-Item -LiteralPath $m).LastWriteTime -gt $since)) } catch { return $false }
}

function Start-AppAndWait([string]$root, [string]$expectVersion, [int]$stableSec = 0) {
    # Запускает exe и ждёт ответа сервера нужной версии, затем $stableSec секунд следит, что процесс жив и отвечает.
    # $true — поднялось и держится. При сбое пишет в update.log, что известно о причине (Write-CrashDiag).
    $exe = Get-AppExe $root
    if (-not $exe) { Log 'ОШИБКА: MaxVision.exe не найден' 'Red'; return $false }
    Log 'запускаю приложение...'
    $started = Get-Date
    # Окно консоли приложения — СВЁРНУТЫМ. Обычное всплывало поверх экрана ровно тогда, когда оператор смотрит на страницу, клик
    # попадал в консоль, включался QuickEdit и приложение замирало на записи в консоль («Failed to fetch», пульса нет).
    $sp = @{ FilePath = $exe; WorkingDirectory = $root; WindowStyle = 'Minimized'; PassThru = $true }
    if ($NoBrowser) { $sp.ArgumentList = @('--no-open') }
    $oldTrial = $env:MV_UPDATE_TRIAL
    if ($script:swapped) { $env:MV_UPDATE_TRIAL = $Root }
    try { $p = Start-Process @sp } catch { Log ("не удалось запустить приложение: " + $_.Exception.Message) 'Yellow'; return $false }
    finally { $env:MV_UPDATE_TRIAL = $oldTrial }
    $null = $p.Handle                                    # без этого Windows PowerShell 5.1 не отдаёт ExitCode после выхода процесса
    $deadline = $started.AddSeconds(90)
    $answered = $false
    while ((Get-Date) -lt $deadline) {
        Start-Sleep -Seconds 2
        if ($p.HasExited) {
            Log ("процесс приложения завершился через {0:N0} с после запуска" -f ((Get-Date) - $started).TotalSeconds) 'Yellow'
            Write-CrashDiag $root $started $p
            return $false
        }
        if (Test-AppCrashed $root $started) { Log 'приложение вылетело при запуске (отчёт в logs\crashes)' 'Yellow'; Write-CrashDiag $root $started $p; return $false }
        try {
            $v = [string](Get-LocalJson "http://127.0.0.1:$Port/api/debug/info").version
            if ($v) {
                if ($expectVersion -and $v -ne $expectVersion) { Log "приложение отвечает, но версия $v (ждали $expectVersion)" 'Yellow'; return $false }
                Log "приложение запущено, версия $v" 'Green'
                $answered = $true
                break
            }
        } catch {}
    }
    if (-not $answered) { Log 'приложение не ответило за 90 секунд' 'Yellow'; Write-CrashDiag $root $started $p; return $false }
    if ($stableSec -le 0) { return $true }

    # Ответило — ещё не значит «поднялось»: после обновления приложение бывало пропадало или зависало через секунды.
    Log "слежу за приложением $stableSec с: не упадёт ли и не зависнет ли..."
    $until = (Get-Date).AddSeconds($stableSec)
    $silent = 0
    while ((Get-Date) -lt $until) {
        Start-Sleep -Seconds 3
        if ($p.HasExited) {
            Log ("приложение завершилось через {0:N0} с после запуска (сразу после того, как ответило)" -f ((Get-Date) - $started).TotalSeconds) 'Yellow'
            Write-CrashDiag $root $started $p
            return $false
        }
        if (Test-AppCrashed $root $started) { Log 'приложение вылетело после запуска (отчёт в logs\crashes)' 'Yellow'; Write-CrashDiag $root $started $p; return $false }
        try { $null = Get-LocalJson "http://127.0.0.1:$Port/api/version" 4000; $silent = 0 }
        catch {
            $silent++
            if ($silent -ge 3) {
                Log 'приложение работает, но не отвечает 3 проверки подряд (около 20 с) — зависло' 'Yellow'
                Write-CrashDiag $root $started $p
                return $false
            }
        }
    }
    Log 'приложение стабильно ✓' 'Green'
    return $true
}

function Restore-OldAutostart([string]$root) {
    # через XML schtasks: Get-ScheduledTask на части ПК задач в корне планировщика не видит
    $f = $null
    try {
        $ErrorActionPreference = 'Continue'
        $xml = (& schtasks.exe /Query /TN MaxVision /XML 2>$null) -join "`r`n"
        if ($LASTEXITCODE -ne 0 -or -not $xml) { return }
        $m = [regex]::Match($xml, '<Command>(.*?)</Command>')
        $cur = [System.Net.WebUtility]::HtmlDecode($m.Groups[1].Value).Trim().Trim('"')
        if ($cur -ne (Join-Path $root 'MaxVision.exe')) { return }                # задача про другую установку
        $cmd = [System.Security.SecurityElement]::Escape('"' + (Join-Path $root 'web_MVS.exe') + '"')
        $xml = $xml.Replace($m.Value, "<Command>$cmd</Command>") -replace '<URI>.*?</URI>', '<URI>\web_MVS</URI>'
        $f = [IO.Path]::GetTempFileName()
        [IO.File]::WriteAllText($f, $xml, [Text.Encoding]::Unicode)
        & schtasks.exe /Create /TN web_MVS /XML $f /F | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "schtasks /Create вернул $LASTEXITCODE" }
        & schtasks.exe /Delete /TN MaxVision /F | Out-Null
        Log 'автозапуск переведён на web_MVS.exe (ставится версия до переименования)'
    } catch { Log ("не удалось вернуть задачу автозапуска: " + $_.Exception.Message + " — включите автозапуск на главной странице заново") 'Yellow' }
    finally { if ($f) { Remove-Item -LiteralPath $f -Force -ErrorAction SilentlyContinue } }
}

# ---------- основной поток ----------
$tmp = Join-Path $env:TEMP ('web_mvs_upd_' + [Guid]::NewGuid().ToString('N'))
$backup = Join-Path $Root '.maxvision-update-rollback'
$transaction = Join-Path $backup 'pending.json'
$script:swapped = $false
$packageNames = @('_internal','MaxVision.exe','web_MVS.exe','SelfCheck.exe','DataMaintenance.exe',
    'DataMaintenance.bat','data_layout.py','run.bat','SelfCheck_HW.bat','NetDiag.bat',
    'UpdateDiag.bat','UpdateDiag.ps1','Uninstall.bat','Uninstall.ps1')
foreach ($addonName in 'CV','Motion','Voice','Level','Video') {
    $packageNames += @("Updater$addonName.bat", "Updater$addonName.ps1")
}

function Complete-Swap {
    # Commit by retiring the journal before removing any saved program files.
    $done = Join-Path $Root ('.maxvision-update-done-' + [guid]::NewGuid().ToString('N'))
    [IO.Directory]::Move($backup,$done)
    $script:swapped = $false
    try { Remove-Item -LiteralPath $done -Recurse -Force -ErrorAction Stop }
    catch { Log "Не удалось очистить временные файлы обновления: $done" 'Yellow' }
}

function Restore-Swap {
    $plan = Get-Content -LiteralPath $transaction -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($plan.format -ne 1 -or '_internal' -notin $plan.replace) { throw 'Повреждён журнал обновления' }
    foreach ($name in $plan.replace) {
        if ($name -notin $packageNames) { throw 'Недопустимый путь в журнале обновления' }
    }
    if ((Get-Item -LiteralPath $backup -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Папка отката содержит ссылку' }
    foreach ($file in (Get-ChildItem -LiteralPath $backup -Force)) {
        if ($file.Name -ne 'pending.json' -and $file.Name -notin $plan.replace -and
            ($file.Name -notlike 'failed-*' -or $file.Name.Substring(7) -notin $plan.replace)) {
            throw 'В папке отката есть посторонние файлы'
        }
    }
    Stop-App
    foreach ($name in $plan.replace) {
        $path = Join-Path $Root $name
        $saved = Join-Path $backup $name
        if (!(Test-Path -LiteralPath $saved) -and $name -in $plan.existed) {
            if (!(Test-Path -LiteralPath $path)) { throw "Нет исходного файла: $name" }
            continue # not moved yet, or already restored
        }
        if (Test-Path -LiteralPath $path) {
            Move-Item -LiteralPath $path -Destination (Join-Path $backup ('failed-' + $name)) -ErrorAction Stop
        }
        if (Test-Path -LiteralPath $saved) {
            Move-Item -LiteralPath $saved -Destination $path -ErrorAction Stop
        }
    }
    Complete-Swap
}

function Begin-Swap([string]$stage) {
    $replace = @($ExeNames)
    foreach ($item in (Get-ChildItem -LiteralPath $stage -Force)) {
        if ($item.Name -in @('update.ps1','update.bat')) { continue }
        if ($item.Name -notin $packageNames -or $item.PSIsContainer -ne ($item.Name -eq '_internal')) {
            throw "В архиве посторонний объект: $($item.Name)"
        }
        if ($item.Name -notin $replace) { $replace += $item.Name }
    }
    $existed = @($replace | Where-Object { Test-Path -LiteralPath (Join-Path $Root $_) })
    foreach ($name in $existed) {
        $item = Get-Item -LiteralPath (Join-Path $Root $name) -Force
        if ($item.PSIsContainer -ne ($name -eq '_internal') -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw "Неожиданный тип файла: $name"
        }
    }
    $work = Join-Path $Root ('.maxvision-update-plan-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $work -ErrorAction Stop | Out-Null
    $record = @{format=1; replace=$replace; existed=$existed} | ConvertTo-Json -Compress
    $bytes = [Text.Encoding]::UTF8.GetBytes($record)
    $file = [IO.File]::Open((Join-Path $work 'pending.json'),'CreateNew','Write','None')
    try { $file.Write($bytes,0,$bytes.Length); $file.Flush($true) } finally { $file.Dispose() }
    [IO.Directory]::Move($work,$backup)
    $script:swapped = $true
    Log 'сохраняю прежнюю версию на случай отката...'
    foreach ($name in $existed) {
        Move-Item -LiteralPath (Join-Path $Root $name) -Destination (Join-Path $backup $name) -ErrorAction Stop
    }
}


function Invoke-Update {
    New-Item -ItemType Directory -Force -Path $tmp | Out-Null
    Write-Host ''
    Log "папка установки: $Root"
    $current = Get-InstalledVersion $Root
    Log "установлена версия: $current"

    # --- какая версия последняя ---
    $asset = $null
    $zipFile = $null
    if ($ZipPath) {
        if (-not (Test-Path -LiteralPath $ZipPath)) { throw "архив не найден: $ZipPath" }
        $zipFile = (Resolve-Path -LiteralPath $ZipPath).Path
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        $za = [System.IO.Compression.ZipFile]::OpenRead($zipFile)
        try {
            $ent = $za.Entries | Where-Object { $_.FullName.Replace([string][char]92, '/') -eq '_internal/VERSION' } | Select-Object -First 1
            if (-not $ent) { throw 'в архиве нет _internal/VERSION — это не архив MaxVision' }
            $sr = New-Object System.IO.StreamReader($ent.Open())
            $latest = $sr.ReadToEnd().Trim()
            $sr.Close()
        } finally { $za.Dispose() }
        Log "версия в архиве $([IO.Path]::GetFileName($zipFile)): $latest"
    } else {
        Log 'проверяю последний релиз...'
        try {
            $rel = Get-Release
            if (-not $rel) { throw 'источники обновлений недоступны' }
            $latest = ([string]$rel.tag_name).Trim().TrimStart('v', 'V')
            $mv = Get-ManifestVersion 'main'                        # версия приложения по манифесту релиза; без манифеста — тег
            if ($mv) { $latest = $mv }
            elseif (-not ($rel.assets | Where-Object { $_.name -like 'web_MVS_*.zip' })) {
                # релиз частичный (приложения в нём нет), а манифест не прочитался: версию приложения по тегу не определить
                throw 'в последнем релизе нет web_MVS_*.zip, а components.json не прочитан — версию приложения определить нельзя'
            }
        } catch {
            Log 'последняя версия: NaN (не удалось определить)' 'Yellow'
            Log ("причина: " + $_.Exception.Message) 'Yellow'
            Log 'Источники обновлений недоступны с этой машины? Скачайте web_MVS_v*.zip на другом компьютере и запустите: update.ps1 -ZipPath <путь к архиву>' 'Yellow'
            throw 'не удалось узнать последнюю версию'
        }
    }
    if (-not (Test-VersionString $latest)) { $latest = 'NaN' }
    Log "последняя версия:  $latest"
    Write-Host ''

    # --- нужно ли обновляться ---
    if ($latest -ne 'NaN' -and $current -ne 'NaN') {
        $cmp = ([version]$latest).CompareTo([version]$current)
        if ($cmp -le 0 -and -not $Force) {
            if ($cmp -eq 0) { Log 'у вас уже последняя версия — обновление не нужно ✓' 'Green' }
            else { Log "у вас версия новее, чем в релизе ($current > $latest) — ничего не меняю" 'Green' }
            Log 'чтобы переустановить принудительно: update.bat -Force'
            $script:exitCode = 2
            return
        }
    }
    if ($current -eq 'NaN') { Log 'установленную версию определить не удалось (NaN) — ставлю последнюю с нуля' 'Yellow' }

    # --- скачать и проверить ---
    if (-not $zipFile) {
        $asset = Get-ComponentAsset (Get-ComponentDef 'main')       # архив приложения: по манифесту (может лежать в одном из прошлых релизов), иначе по маске в последнем
        if (-not $asset) { throw 'не нашёл архив web_MVS_*.zip ни в последнем релизе, ни в релизе из манифеста' }
        $zipFile = Join-Path $tmp $asset.name
        Log ("скачиваю {0} ({1:N1} МБ)..." -f $asset.name, ($asset.size / 1MB))
        Save-ReleaseAsset $asset $zipFile
        if ($asset.size -and ((Get-Item -LiteralPath $zipFile).Length -ne [int64]$asset.size)) { throw "размер архива не совпал ($((Get-Item -LiteralPath $zipFile).Length) вместо $($asset.size))" }
    }
    $stage = Join-Path $tmp 'stage'
    Log 'распаковываю архив...'
    Expand-Archive -LiteralPath $zipFile -DestinationPath $stage -Force
    if (-not (Test-Path -LiteralPath (Join-Path $stage 'web_MVS.exe')) -or -not (Test-Path -LiteralPath (Join-Path $stage '_internal'))) { throw 'в архиве нет web_MVS.exe или _internal — архив неполный' }

    $packed = (Get-Content -LiteralPath (Join-Path $stage '_internal\VERSION') -Raw -Encoding UTF8).Trim()
    if (-not (Test-VersionString $packed) -or $packed -cne $latest) {
        throw "Версия в архиве $packed не совпадает с ожидаемой $latest"
    }

    foreach ($tool in @('DataMaintenance.exe','DataMaintenance.bat','data_layout.py','SelfCheck.exe')) {
        if ((Test-Path -LiteralPath (Join-Path $Root $tool)) -and !(Test-Path -LiteralPath (Join-Path $stage $tool) -PathType Leaf)) {
            throw "Неполный комплект программы: отсутствует $tool"
        }
    }
    # Preserve settings before replacing the application. Older utilities only have a menu.
    $maintenance = Join-Path $Root 'DataMaintenance.exe'
    $launcher = Join-Path $Root 'DataMaintenance.bat'
    if ((Test-Path -LiteralPath $launcher) -and (Select-String -LiteralPath $launcher -SimpleMatch '--archive-configs' -Quiet)) {
        if (-not (Test-Path -LiteralPath $maintenance)) { throw 'DataMaintenance.exe отсутствует' }
        & $maintenance --archive-configs
        if ($LASTEXITCODE -ne 0) { throw 'Не удалось сохранить конфигурации. Обновление остановлено.' }
    }

    # --- остановить, заменить с откатом ---
    Stop-App
    Begin-Swap $stage
    Log 'копирую новую версию...'
    # update.bat / update.ps1 не затираем посреди работы: сам скрипт обновим в самом конце
    Get-ChildItem -LiteralPath $stage -Force | Where-Object { $_.Name -notin @('update.bat', 'update.ps1') } |
        Copy-Item -Destination $Root -Recurse -Force -ErrorAction Stop
    $installed = Get-InstalledVersion $Root
    Log "файлы заменены, теперь в папке версия: $installed"

    # --- запустить и убедиться, что поднялось ---
    $up = $true
    if (-not $NoRestart) {
        $up = Start-AppAndWait $Root $installed $StableSec
        if (-not $up) {
            # одна повторная попытка: после обновления приложение бывало пропадало разово, помогал обычный перезапуск;
            # откатывать прежнюю версию из-за разового сбоя не нужно, а если упало и второй раз — откат ниже
            Log 'приложение не удержалось после запуска — останавливаю и запускаю ещё раз' 'Yellow'
            Stop-App
            $up = Start-AppAndWait $Root $installed $StableSec
        }
    }
    if (-not $up) {
        Log 'новая версия не поднялась — возвращаю прежнюю' 'Red'
        Restore-Swap
        $back = Get-InstalledVersion $Root
        Log "откат выполнен, снова версия $back"
        Start-AppAndWait $Root $back | Out-Null
        throw 'обновление не удалось, возвращена прежняя версия (подробности выше и в update.log)'
    }

    # поставили версию до переименования (нет MaxVision.exe) — задачу автозапуска вернуть под прежние имя и exe
    if (-not (Test-Path -LiteralPath (Join-Path $stage 'MaxVision.exe'))) { Restore-OldAutostart $Root }

    Complete-Swap
    # Replace the updater atomically only after the application has been accepted.
    $incoming = Join-Path $stage 'update.ps1'
    if (Test-Path -LiteralPath $incoming -PathType Leaf) {
        $target = Join-Path $Root 'update.ps1'
        $pendingScript = Join-Path $Root ('update-' + [guid]::NewGuid().ToString('N') + '.tmp')
        try {
            Copy-Item -LiteralPath $incoming -Destination $pendingScript -ErrorAction Stop
            if (Test-Path -LiteralPath $target) { [IO.File]::Replace($pendingScript, $target, $pendingScript + '.old') }
            else { [IO.File]::Move($pendingScript, $target) }
            Remove-Item -LiteralPath ($pendingScript + '.old') -ErrorAction SilentlyContinue
        } catch { Log 'Сохранён прежний update.ps1. Проверьте права на замену скрипта.' 'Yellow' }
    }
    Write-Host ''
    Log "ГОТОВО: было $current  →  стало $installed" 'Green'
}

# ---------- Python для дополнений ----------
# Основному приложению (exe) Python не нужен: он вшит. Нужен только дополнениям (cv, video, motion): setup.bat создаёт .venv
# командой python -m venv. Нет подходящего Python на машине — ставим официальный установщик с python.org молча, для всех пользователей.
# Установщик закреплён по версии и sha256 (на странице релиза python.org только MD5), плюс проверяется подпись Python Software Foundation.
$PyVersion = '3.12.10'
$PyInstallerName = "python-$PyVersion-amd64.exe"
$PyUrl = "https://www.python.org/ftp/python/$PyVersion/$PyInstallerName"
$PySize = 26964224
$PySha256 = '67b5635e80ea51072b87941312d00ec8927c4db9ba18938f7ad2d27b328b95fb'

function Test-PythonExe([string]$exe) {
    # запускается и умеет создавать venv (в установке есть pip и модуль venv)
    if (-not $exe -or -not (Test-Path -LiteralPath $exe)) { return $false }
    try {
        $o = & $exe -c "import sys, venv, ensurepip; print('ok' if sys.version_info[:2] in [(3,10),(3,11),(3,12)] else 'ver')"
        return ([string]$o).Trim() -eq 'ok'
    } catch { return $false }
}

function Find-Python {
    # ищет установленный Python 3.12 / 3.11 / 3.10 (в таком порядке): реестр (как пишет установщик python.org), потом PATH.
    # Заглушка Microsoft Store (WindowsApps\python.exe) не годится — она открывает магазин, а не Python
    foreach ($ver in @('3.12', '3.11', '3.10')) {
        foreach ($key in @("HKLM:\SOFTWARE\Python\PythonCore\$ver\InstallPath", "HKCU:\SOFTWARE\Python\PythonCore\$ver\InstallPath",
                           "HKLM:\SOFTWARE\WOW6432Node\Python\PythonCore\$ver\InstallPath")) {
            try {
                $item = Get-ItemProperty -LiteralPath $key -ErrorAction Stop
                $exe = [string]$item.ExecutablePath
                if (-not $exe -and $item.'(default)') { $exe = Join-Path ([string]$item.'(default)') 'python.exe' }
                if (Test-PythonExe $exe) { return $exe }
            } catch {}
        }
    }
    $cmd = Get-Command python.exe -ErrorAction SilentlyContinue | Where-Object { $_.Source -notlike '*\WindowsApps\*' } | Select-Object -First 1
    if ($cmd -and (Test-PythonExe $cmd.Source)) { return $cmd.Source }
    return $null
}

function Test-PythonInstallerSignature([string]$file) {
    $s = Get-AuthenticodeSignature -LiteralPath $file
    if ($s.Status -ne 'Valid' -or [string]$s.SignerCertificate.Subject -notmatch 'O=Python Software Foundation') {
        throw ("подпись установщика Python не подтверждена ({0}): {1}" -f $s.Status, $file)
    }
}

function Ensure-Python {
    # возвращает путь к python.exe: найденный на машине или только что установленный
    $exe = Find-Python
    if ($exe) { Log "Python найден: $exe"; return $exe }
    Log "подходящего Python (3.10–3.12) на машине нет — ставлю Python $PyVersion с python.org" 'Cyan'
    $inst = $null
    if ($PythonInstaller) {
        if (-not (Test-Path -LiteralPath $PythonInstaller)) { throw "установщик Python не найден: $PythonInstaller" }
        $inst = (Resolve-Path -LiteralPath $PythonInstaller).Path
        Log "установщик Python из файла: $inst"
    } elseif ($ZipDir -and (Test-Path -LiteralPath $ZipDir)) {
        $f = Get-ChildItem -LiteralPath $ZipDir -Filter 'python-3.12.*-amd64.exe' -File -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 1
        if ($f) { $inst = $f.FullName; Log "установщик Python из папки: $($f.Name)" }
    }
    if (-not $inst) {
        $inst = Join-Path $tmp $PyInstallerName
        Log ("скачиваю {0} ({1:N1} МБ) с python.org..." -f $PyInstallerName, ($PySize / 1MB))
        try { Save-Download $PyUrl $inst $PySize $PySha256 }
        catch {
            Log ("python.org недоступен: " + $_.Exception.Message) 'Yellow'
            Log "Скачайте $PyUrl на другом компьютере и запустите: update.ps1 -PythonInstaller <путь к файлу>" 'Yellow'
            throw 'не удалось скачать установщик Python'
        }
    }
    Test-PythonInstallerSignature $inst
    $pylog = Join-Path $Root 'python_install.log'
    Log 'устанавливаю Python (тихо, для всех пользователей) — около минуты...'
    $p = Start-Process -FilePath $inst -ArgumentList ('/quiet InstallAllUsers=1 PrependPath=1 Include_test=0 Include_launcher=0 Include_doc=0 /log "' + $pylog + '"') -Wait -PassThru
    $exe = Find-Python
    if (-not $exe) { throw "Python не установился (код $($p.ExitCode)); подробности в $pylog" }
    Log "Python установлен: $exe" 'Green'
    return $exe
}

function Test-VenvBroken([string]$venvDir) {
    # venv привязан к тому Python, из которого создан (home в pyvenv.cfg); Python удалили — venv мёртв и его надо создать заново
    $cfg = Join-Path $venvDir 'pyvenv.cfg'
    if (-not (Test-Path -LiteralPath $cfg)) { return $false }
    foreach ($line in (Get-Content -LiteralPath $cfg -ErrorAction SilentlyContinue)) {
        if ($line -match '^\s*home\s*=\s*(.+?)\s*$') { return -not (Test-Path -LiteralPath (Join-Path $Matches[1] 'python.exe')) }
    }
    return $false
}

# ---------- компоненты: основное приложение + дополнения (сервисы рядом) ----------
# Один релиз GitHub несёт все архивы одной версии: web_MVS_v*.zip, cv_service_v*.zip, video_service_v*.zip, motion_service_v*.zip, level_service_v*.zip, voice_service_v*.zip.
# Что обновлять — выбирает меню (или -Components main,cv,video,motion,level,voice); прошлый выбор помнится в update_choice.json.
$ComponentDefs = @(
    @{ Key = 'main';   Title = 'Основное приложение (MaxVision)';           Dir = '';               Asset = 'web_MVS_*.zip';       Marker = '';                Heavy = $false },
    @{ Key = 'cv';     Title = 'CV микроскопа (cv_service)';               Dir = 'cv_service';     Asset = 'cv_service_*.zip';    Marker = 'detector.py';     Heavy = $true },
    @{ Key = 'video';  Title = 'Видео-ролик микроскопа (video_service)';   Dir = 'video_service';  Asset = 'video_service_*.zip'; Marker = 'render.py';       Heavy = $false },
    @{ Key = 'motion'; Title = 'CV RTSP / движение (motion_service)';      Dir = 'motion_service'; Asset = 'motion_service_*.zip'; Marker = 'motion_engine.py'; Heavy = $false },
    @{ Key = 'level';  Title = 'Уровень жидкости / YOLO (level_service)';  Dir = 'level_service';  Asset = 'level_service_*.zip';  Marker = 'seg_model.py';     Heavy = $true },
    @{ Key = 'voice';  Title = 'Звуки камеры / PT-модель (voice_service)'; Dir = 'voice_service';  Asset = 'voice_service_*.zip';  Marker = 'cls_model.py';     Heavy = $true }
)
$script:addonResults = New-Object System.Collections.ArrayList
$script:relCache = $null
$script:relTried = $false

function Get-ComponentDef([string]$key) { return ($ComponentDefs | Where-Object { $_.Key -eq $key } | Select-Object -First 1) }
function Test-AddonInstalled($d) { return (Test-Path -LiteralPath (Join-Path (Join-Path $Root $d.Dir) $d.Marker)) }
function Get-AddonVersion($d) {
    $f = Join-Path (Join-Path $Root $d.Dir) 'VERSION'
    if (Test-Path -LiteralPath $f) {
        try { $v = ((Get-Content -LiteralPath $f -Raw -ErrorAction Stop) -as [string]).Trim().TrimStart('v', 'V'); if (Test-VersionString $v) { return $v } } catch {}
    }
    return 'NaN'
}

function Get-Release {
    if ($script:relTried) { return $script:relCache }
    $script:relTried = $true
    $sources = if ($repo -ceq 'm228/web_MVS') { 'Gitea','GitHub' } else { 'GitHub' }
    $tag = ''
    foreach ($source in $sources) {
        try {
            $rel = Read-RemoteRelease $source $tag
            $tag = $rel.tag_name # если отказал манифест, резерв должен отдать тот же релиз
            $m = Read-ReleaseManifest $rel
            if ($source -eq 'Gitea' -and -not $m) { throw 'нет components.json' }
            $script:manifest = $m
            $script:manifestTried = $true
            $script:releaseSource = $source
            $script:relCache = $rel
            Log "Источник метаданных: $source · $($rel.tag_name)"
            return $rel
        } catch { Log "$source : $($_.Exception.Message)" 'Yellow' }
    }
    return $null
}

$script:manifest = $null
$script:manifestTried = $false
$script:tagRelCache = @{}
$script:releaseSource = 'GitHub'

function Read-RemoteRelease([string]$source, [string]$tag = '') {
    if ($tag -and $tag -notmatch '^v\d+(\.\d+){1,3}$') { throw "Некорректный тег: $tag" }
    $base = if ($source -eq 'Gitea') { 'https://176.108.253.66/updates/releases' } else { "https://api.github.com/repos/$repo/releases" }
    $suffix = if ($tag) { "tags/$tag" } else { 'latest' }
    $rel = Invoke-RestMethod -Uri "$base/$suffix" -Headers @{ 'User-Agent' = 'web_MVS-update' } -UseBasicParsing -TimeoutSec 12
    if ($rel.tag_name -notmatch '^v\d+(\.\d+){1,3}$' -or ($tag -and $rel.tag_name -cne $tag) -or $rel.draft -or $rel.prerelease) {
        throw "Некорректные данные релиза $source/$suffix"
    }
    $needHash = ([version]$rel.tag_name.Substring(1) -ge [version]'3.0.104')
    $files = @{}
    $download = if ($source -eq 'Gitea') { 'https://176.108.253.66/updates/assets' } else { "https://github.com/$repo/releases/download" }
    foreach ($item in $rel.assets) {
        $name = [string]$item.name
        if ($name -notmatch '^[A-Za-z0-9][A-Za-z0-9_.-]*$' -or $files.ContainsKey($name)) { throw 'Некорректное или повторное имя вложения релиза' }
        $files[$name] = $true
        # The exact GitHub release predates SHA256SUMS on the Gitea gateway.
        if ($repo -ceq 'm228/web_MVS' -and $rel.tag_name -ceq 'v3.0.105') {
            $pinned = @{
                'components.json' = 'sha256:917492ca541ea938fb25608949a8926ef93dc10525277deadbecee14dd4abf41'
                'web_MVS_v3.0.176.zip' = 'sha256:23e59608b13478d11d442498c59f0a34e9843cfe3f6e5cde3319f84ebda4e475'
            }[$name]
            if ($pinned) {
                if ($item.digest -and $item.digest -cne $pinned) { throw "Изменился SHA-256 исходного релиза $name" }
                $item | Add-Member NoteProperty digest $pinned -Force
            }
        }
        if ($needHash -and ($name -eq 'components.json' -or $name -like '*.zip') -and $item.digest -notmatch '^sha256:[a-f0-9]{64}$') {
            throw "В метаданных нет SHA-256 файла $name"
        }
        $item | Add-Member NoteProperty browser_download_url "$download/$($rel.tag_name)/$name" -Force
    }
    if ($needHash -and -not $files.ContainsKey('components.json')) { throw 'Нет components.json нового релиза' }
    return $rel
}

function Read-ReleaseManifest($rel) {
    $a = $rel.assets | Where-Object name -ceq 'components.json' | Select-Object -First 1
    if (-not $a) { return $null }
    $r = Invoke-WebRequest -Uri $a.browser_download_url -Headers @{ 'User-Agent' = 'web_MVS-update' } -UseBasicParsing -TimeoutSec 15
    $bytes = $r.RawContentStream.ToArray()
    if ($a.size -and $bytes.Length -ne [int64]$a.size) { throw 'Неверный размер components.json' }
    if ($a.digest -match '^sha256:([a-fA-F0-9]{64})$') {
        $expected = $Matches[1]
        $hasher = [Security.Cryptography.SHA256]::Create()
        try { $actual = [BitConverter]::ToString($hasher.ComputeHash($bytes)).Replace('-','') } finally { $hasher.Dispose() }
        if ($actual -ne $expected) { throw 'SHA-256 components.json не совпал' }
    }
    $txt = [Text.Encoding]::UTF8.GetString($bytes)
    $m = ([string]$txt).TrimStart([char]0xFEFF) | ConvertFrom-Json
    if (-not $m.components.main -or ('v' + $m.release) -cne $rel.tag_name) { throw 'Повреждён манифест релиза' }
    return $m
}

function Get-Manifest {
    if ($script:manifestTried) { return $script:manifest }
    $rel = Get-Release
    if ($rel -and -not $script:manifestTried) {
        $script:manifest = Read-ReleaseManifest $rel
        $script:manifestTried = $true
    }
    return $script:manifest
}

function Get-ManifestVersion([string]$key) {
    $m = Get-Manifest
    if ($m -and $m.components) {
        $c = $m.components.$key
        if ($c) {
            $v = if ($c -is [string]) { $c } else { [string]$c.version }
            $v = $v.Trim().TrimStart('v','V')
            if (Test-VersionString $v) { return $v }
        }
    }
    return $null
}

function Get-TaggedRelease([string]$source, [string]$tag) {
    $key = "$source/$tag"
    if (-not $script:tagRelCache.ContainsKey($key)) {
        $script:tagRelCache[$key] = Read-RemoteRelease $source $tag
    }
    return $script:tagRelCache[$key]
}

function Get-ComponentAsset($d) {
    $rel = Get-Release
    if (-not $rel) { return $null }
    $m = Get-Manifest
    $entry = if ($m) { $m.components.($d.Key) }
    $tag = $rel.tag_name
    $name = ''
    if ($entry.tag -or $entry.asset) {
        $tag = [string]$entry.tag
        $name = [string]$entry.asset
        if ($tag -notmatch '^v\d+(\.\d+){1,3}$' -or $name -notmatch '^[A-Za-z0-9][A-Za-z0-9_.-]*$' -or $name -notlike $d.Asset) { throw 'Некорректная ссылка на архив в манифесте' }
    }
    $sources = @($script:releaseSource)
    if ($script:releaseSource -eq 'Gitea') { $sources += 'GitHub' }
    foreach ($source in $sources) {
        try {
            $r = if ($tag -ceq $rel.tag_name -and $source -eq $script:releaseSource) { $rel } else { Get-TaggedRelease $source $tag }
            $a = if ($name) { $r.assets | Where-Object name -ceq $name | Select-Object -First 1 }
                 else { $r.assets | Where-Object name -like $d.Asset | Select-Object -First 1 }
            if (-not $a) { throw "нет $($d.Asset)" }
            if ($a.name -notmatch '^[A-Za-z0-9][A-Za-z0-9_.-]*$') { throw 'Недопустимое имя файла в релизе' }
            $a | Add-Member NoteProperty ReleaseSource $source -Force
            $a | Add-Member NoteProperty ReleaseTag $tag -Force
            return $a
        } catch { Log "$source/$tag : $($_.Exception.Message)" 'Yellow' }
    }
    return $null
}

function Save-ReleaseAsset($asset, [string]$path) {
    if (-not $asset -or [int64]$asset.size -le 0) { throw 'Нет файла или размера архива' }
    $source = $asset.ReleaseSource
    $tag = $asset.ReleaseTag
    $name = $asset.name
    $size = [int64]$asset.size
    $sha = Get-AssetSha $asset
    $separatePart = $false
    foreach ($attempt in 1,2) {
        Log "Источник загрузки: $source · $tag/$name"
        # A partial can survive a source change only when content has a confirmed SHA-256.
        $identity = "$tag-$name-$size-$sha"
        if ($separatePart) { $identity += "-$source" }
        $etag = ''
        if (-not $sha) {
            # A strong ETag permits resuming within this source only.
            try {
                $head = Invoke-WebRequest -Uri $asset.browser_download_url -Method Head -UseBasicParsing -TimeoutSec 10
                $candidate = [string]$head.Headers['ETag']
                if ($candidate -match '^"([a-zA-Z0-9_-]{1,80})"$' -and [int64]$head.Headers['Content-Length'] -eq $size) {
                    $etag = $candidate
                    $identity += "-" + $repo.Replace('/','_') + "-$source-" + $Matches[1]
                }
            } catch {}
            if (-not $etag) { $identity += '-' + [Guid]::NewGuid().ToString('N') }
        }
        # Allow a slow first installation, but never let a trickling source occupy the updater indefinitely.
        $deadline = [datetime]::UtcNow.AddSeconds(120 + $size / 16KB)
        $idle = if ($source -eq 'Gitea') { 2 } else { 15 }
        try {
            Save-Download $asset.browser_download_url $path $size $sha -maxIdle $idle -identity $identity -allowResume ([bool]($sha -or $etag)) -ifRange $etag -deadline $deadline
            return
        } catch {
            if ($source -ne 'Gitea') { throw }
            Log "Gitea: $($_.Exception.Message) — проверяю этот файл на GitHub" 'Yellow'
        }
        $alt = (Get-TaggedRelease 'GitHub' $tag).assets | Where-Object name -ceq $name | Select-Object -First 1
        $altSha = Get-AssetSha $alt
        if (-not $alt -or [int64]$alt.size -ne $size -or ($sha -and $altSha -and $altSha -ne $sha)) { throw "Файл GitHub отличается: $tag/$name" }
        $asset = $alt
        $source = 'GitHub'
        $separatePart = -not ($altSha -and $sha)
        if ($altSha) { $sha = $altSha }
    }
}

function Get-ZipDirVersion([string]$zip) {
    # версия внутри архива: у основного приложения _internal/VERSION, у дополнений VERSION
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $za = [System.IO.Compression.ZipFile]::OpenRead($zip)
    try {
        $ent = $za.Entries | Where-Object { $n = $_.FullName.Replace([string][char]92, '/'); $n -eq 'VERSION' -or $n -eq '_internal/VERSION' } | Select-Object -First 1
        if (-not $ent) { return 'NaN' }
        $sr = New-Object System.IO.StreamReader($ent.Open()); try { $v = $sr.ReadToEnd().Trim().TrimStart('v', 'V') } finally { $sr.Close() }
        if (Test-VersionString $v) { return $v } else { return 'NaN' }
    } finally { $za.Dispose() }
}

function Find-ZipInDir($d) {
    if (-not $ZipDir -or -not (Test-Path -LiteralPath $ZipDir)) { return $null }
    $pat = $d.Asset -replace '_\*', '_v*'
    return (Get-ChildItem -LiteralPath $ZipDir -Filter $pat -File -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 1)
}

function Get-LatestVersionFor($d) {
    # что доступно: из папки с архивами (-ZipDir) или из релиза GitHub; 'NaN', если неизвестно
    $z = Find-ZipInDir $d
    if ($z) { return (Get-ZipDirVersion $z.FullName) }
    if ($ZipDir) { return 'NaN' }
    $rel = Get-Release
    $mv = Get-ManifestVersion $d.Key
    if ($mv) { return $mv }
    if ($rel) { $v = ([string]$rel.tag_name).Trim().TrimStart('v', 'V'); if (Test-VersionString $v) { return $v } }
    return 'NaN'
}

function Get-ChoiceFile { return (Join-Path $Root 'update_choice.json') }
function Read-Choice {
    try { return @((Get-Content -LiteralPath (Get-ChoiceFile) -Raw -Encoding UTF8 | ConvertFrom-Json).components) } catch { return @() }
}
function Save-Choice($keys) {
    try { (@{ components = @($keys) } | ConvertTo-Json -Compress) | Out-File -FilePath (Get-ChoiceFile) -Encoding utf8 } catch {}
}

function Read-ComponentList([string]$text) {
    # "main,cv" / "main cv" / "all" -> список ключей (только известные)
    $keys = @()
    foreach ($t in ($text -split '[,;\s]+')) {
        $t = $t.Trim().ToLower()
        if (-not $t) { continue }
        if ($t -eq 'all') { return @($ComponentDefs | ForEach-Object { $_.Key }) }
        if (Get-ComponentDef $t) { $keys += $t } else { throw "неизвестный компонент '$t' (допустимо: main, cv, video, motion, level, voice, all)" }
    }
    return @($keys | Select-Object -Unique)
}

function Show-Menu {
    # интерактивный выбор; возвращает список ключей или $null (выход)
    $remembered = @(Read-Choice | Where-Object { Get-ComponentDef $_ })
    if ($remembered.Count -gt 0) { $sel = $remembered }
    else { $sel = @('main') + @($ComponentDefs | Where-Object { $_.Key -ne 'main' -and (Test-AddonInstalled $_) } | ForEach-Object { $_.Key }) }
    Write-Host ''
    Log 'проверяю версии компонентов...'
    $rows = @()
    $i = 0
    foreach ($d in $ComponentDefs) {
        $i++
        if ($d.Key -eq 'main') { $cur = Get-InstalledVersion $Root; $have = $true }
        else { $have = Test-AddonInstalled $d; $cur = if ($have) { Get-AddonVersion $d } else { 'не установлено' } }
        $rows += [pscustomobject]@{ N = $i; Def = $d; Cur = $cur; Latest = (Get-LatestVersionFor $d) }
    }
    while ($true) {
        Write-Host ''
        Write-Host 'Что обновить?' -ForegroundColor Cyan
        foreach ($r in $rows) {
            $mark = if ($sel -contains $r.Def.Key) { 'x' } else { ' ' }
            Write-Host ("  [{0}] {1}. {2,-46} {3} → {4}" -f $mark, $r.N, $r.Def.Title, $r.Cur, $r.Latest)
        }
        Write-Host ''
        $ans = Read-Host 'Номера через пробел (напр. 1 4), A — всё, Enter — как отмечено, Q — выход'
        $a = ([string]$ans).Trim().ToLower()
        if ($a -eq '') { if ($sel.Count -eq 0) { Write-Host 'Ничего не отмечено.' -ForegroundColor Yellow; continue } return $sel }
        if ($a -eq 'q') { return $null }
        if ($a -eq 'a') { $sel = @($ComponentDefs | ForEach-Object { $_.Key }); continue }
        $picked = @()
        $bad = $false
        foreach ($t in ($a -split '[,;\s]+')) {
            if (-not $t) { continue }
            if ($t -match '^\d+$' -and [int]$t -ge 1 -and [int]$t -le $rows.Count) { $picked += $rows[[int]$t - 1].Def.Key } else { $bad = $true }
        }
        if ($bad -or $picked.Count -eq 0) { Write-Host 'Не понял. Пример: 1 4' -ForegroundColor Yellow; continue }
        $sel = @($picked | Select-Object -Unique)
    }
}

function Stop-Addon([string]$dir) {
    # останавливает сервис дополнения (процессы из его .venv и их дочерние) — файлы можно заменять;
    # приложение (сторож services.py) само поднимет сервис заново в течение минуты, а при перезапуске приложения — сразу
    $venv = (Join-Path $dir '.venv') + '\'
    $procs = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object { $_.ExecutablePath -and $_.ExecutablePath.StartsWith($venv, [StringComparison]::OrdinalIgnoreCase) })
    if ($procs.Count -eq 0) { return }
    Log ("останавливаю сервис в {0} (процессов: {1})..." -f (Split-Path -Leaf $dir), $procs.Count)
    foreach ($pr in $procs) {
        Get-CimInstance Win32_Process -Filter ("ParentProcessId = {0}" -f $pr.ProcessId) -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
        Stop-Process -Id $pr.ProcessId -Force -ErrorAction SilentlyContinue
    }
    Start-Sleep -Seconds 2
}

function Add-AddonResult([string]$key, [string]$status, [string]$text) {
    [void]$script:addonResults.Add([pscustomobject]@{ Key = $key; Status = $status; Text = $text })
}

function Update-Addon($d) {
    $dir = Join-Path $Root $d.Dir
    $title = $d.Title
    Write-Host ''
    Log "=== $title ==="
    try {
        $installed = Test-AddonInstalled $d
        $cur = if ($installed) { Get-AddonVersion $d } else { 'не установлено' }
        Log "установлено: $cur"

        # --- источник: папка с архивами или релиз GitHub ---
        $zip = $null; $asset = $null; $latest = 'NaN'
        $zf = Find-ZipInDir $d
        if ($zf) { $zip = $zf.FullName; $latest = Get-ZipDirVersion $zip; Log "архив: $($zf.Name) (версия $latest)" }
        elseif ($ZipDir) { throw "в папке $ZipDir нет архива $($d.Asset -replace '_\*', '_v*')" }
        else {
            $rel = Get-Release
            if (-not $rel) { throw 'не удалось получить релиз (нет связи?). Скачайте архивы на другом компьютере и запустите с -ZipDir <папка>' }
            $latest = ([string]$rel.tag_name).Trim().TrimStart('v', 'V')
            $mv = Get-ManifestVersion $d.Key            # у каждого компонента своя версия (манифест релиза); без манифеста — тег
            if ($mv) { $latest = $mv }
        }
        Log "доступно: $latest"
        if ($installed -and (Test-VersionString $latest) -and (Test-VersionString $cur) -and -not $Force) {
            if (([version]$latest).CompareTo([version]$cur) -le 0) {
                Log 'уже последняя версия ✓' 'Green'
                Add-AddonResult $d.Key 'ok' "$cur (без изменений)"
                return
            }
        }

        # --- тяжёлая первая установка — только с подтверждением ---
        if (-not $installed -and $d.Heavy -and -not $Yes) {
            if ($NoMenu) { throw 'первая установка тяжёлая (несколько ГБ: torch) — подтвердите её (галочка/ключ -Yes)' }
            $ans = Read-Host 'Первая установка тянет несколько ГБ (torch, ultralytics) и занимает время. Установить сейчас? [y/N]'
            if ($ans.Trim().ToLower() -notin @('y', 'yes', 'д', 'да')) { Log 'пропускаю по вашему решению'; Add-AddonResult $d.Key 'skip' 'пропущено'; return }
        }

        # --- скачать и проверить ---
        if (-not $zip) {
            $asset = Get-ComponentAsset $d                  # по манифесту (tag/asset — в каком релизе лежит архив), иначе по маске в последнем релизе
            if (-not $asset) { throw "не нашёл архив $($d.Asset) ни в последнем релизе, ни в релизе из манифеста" }
            $zip = Join-Path $tmp $asset.name
            Log ("скачиваю {0} ({1:N1} МБ)..." -f $asset.name, ($asset.size / 1MB))
            Save-ReleaseAsset $asset $zip
            if ($asset.size -and ((Get-Item -LiteralPath $zip).Length -ne [int64]$asset.size)) { throw 'размер архива не совпал — скачивание повреждено' }
        }
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        $za = [System.IO.Compression.ZipFile]::OpenRead($zip)
        try { $ok = @($za.Entries | Where-Object { $_.FullName.Replace([string][char]92, '/') -eq $d.Marker }).Count -gt 0 } finally { $za.Dispose() }
        if (-not $ok) { throw "в архиве нет $($d.Marker) — это не архив $($d.Dir)" }

        $stage = Join-Path $tmp ('stage_' + $d.Key)
        Expand-Archive -LiteralPath $zip -DestinationPath $stage -Force
        $reqOld = if (Test-Path -LiteralPath (Join-Path $dir 'requirements.txt')) { (Get-FileHash -LiteralPath (Join-Path $dir 'requirements.txt')).Hash } else { '' }

        # --- остановить сервис, заменить с откатом (.venv, data, model, video в архиве нет — не затрагиваются) ---
        Stop-Addon $dir
        New-Item -ItemType Directory -Force -Path $dir | Out-Null
        $bk = Join-Path (Join-Path $Root '.update_backup') $d.Dir
        if (Test-Path -LiteralPath $bk) { Remove-Item -LiteralPath $bk -Recurse -Force -ErrorAction SilentlyContinue }
        New-Item -ItemType Directory -Force -Path $bk | Out-Null
        $names = @(Get-ChildItem -LiteralPath $stage -Force | ForEach-Object { $_.Name })
        foreach ($n in $names) { $s = Join-Path $dir $n; if (Test-Path -LiteralPath $s) { Copy-Item -LiteralPath $s -Destination $bk -Recurse -Force } }
        try {
            Get-ChildItem -LiteralPath $stage -Force | Copy-Item -Destination $dir -Recurse -Force -ErrorAction Stop
        } catch {
            Log ("ошибка копирования: " + $_.Exception.Message + " — возвращаю прежние файлы") 'Red'
            Get-ChildItem -LiteralPath $bk -Force | Copy-Item -Destination $dir -Recurse -Force -ErrorAction SilentlyContinue
            throw
        }
        Remove-Item -LiteralPath $bk -Recurse -Force -ErrorAction SilentlyContinue
        $now = Get-AddonVersion $d
        Log "файлы заменены, версия в папке: $now" 'Green'

        # --- окружение (venv): первый раз — setup.bat; потом — только если изменился requirements.txt ---
        $py = Join-Path $dir '.venv\Scripts\python.exe'
        $reqNew = if (Test-Path -LiteralPath (Join-Path $dir 'requirements.txt')) { (Get-FileHash -LiteralPath (Join-Path $dir 'requirements.txt')).Hash } else { '' }
        $venvDir = Join-Path $dir '.venv'
        if ((Test-Path -LiteralPath $py) -and (Test-VenvBroken $venvDir)) {
            Log 'окружение (.venv) привязано к удалённому Python — создаю заново' 'Yellow'
            Remove-Item -LiteralPath $venvDir -Recurse -Force
        }
        if (-not (Test-Path -LiteralPath $py)) {
            if (-not $NoPython) { $env:PYTHON_EXE = Ensure-Python }   # setup.bat берёт этот Python (PATH после установки в этом процессе не обновится)
            Log 'первая установка: создаю окружение и ставлю зависимости (setup.bat) — это может занять время...' 'Cyan'
            $nul = Join-Path $tmp 'empty_stdin.txt'; New-Item -ItemType File -Force -Path $nul | Out-Null
            # stdin из пустого файла: pause в конце setup.bat не ждёт нажатия клавиши; внешние кавычки снимет сам cmd /c
            $cmdLine = '/c ""' + (Join-Path $dir 'setup.bat') + '" < "' + $nul + '""'
            $pr = Start-Process -FilePath 'cmd.exe' -ArgumentList $cmdLine -WorkingDirectory $dir -Wait -PassThru -NoNewWindow
            if (-not (Test-Path -LiteralPath $py)) { throw "setup.bat не создал окружение (код $($pr.ExitCode)); запустите $($d.Dir)\setup.bat вручную и посмотрите ошибку" }
            Log 'окружение готово' 'Green'
        } elseif ($reqOld -ne $reqNew) {
            if ($d.Heavy) { Log "requirements.txt изменился — запустите $($d.Dir)\setup.bat вручную (там тяжёлые пакеты)" 'Yellow' }
            else {
                Log 'зависимости изменились — обновляю пакеты...' 'Cyan'
                & $py -m pip install -q -r (Join-Path $dir 'requirements.txt')
                if ($LASTEXITCODE -ne 0) { throw 'pip не смог обновить зависимости (смотрите вывод выше)' }
            }
        }
        Add-AddonResult $d.Key 'updated' "$cur → $now"
    } catch {
        Log ("ОШИБКА ($title): " + $_.Exception.Message) 'Red'
        Add-AddonResult $d.Key 'fail' $_.Exception.Message
        $script:exitCode = 1
    }
}

function Invoke-All {
    New-Item -ItemType Directory -Force -Path $tmp | Out-Null
    # 1) что обновлять
    $sel = @()
    if ($Components) { $sel = Read-ComponentList $Components }
    elseif ($ZipPath) { $sel = @('main') }                       # прежнее поведение: архив основного приложения
    elseif ($NoMenu -or -not [Environment]::UserInteractive) { $sel = @('main') }
    else {
        $sel = Show-Menu
        if ($null -eq $sel) { Log 'выход без изменений'; $script:exitCode = 0; return }
    }
    if ($sel.Count -eq 0) { Log 'не выбрано ни одного компонента'; return }
    Save-Choice $sel
    Log ("обновляю: " + (($sel | ForEach-Object { (Get-ComponentDef $_).Key }) -join ', '))

    # 2) основное приложение из папки с архивами (-ZipDir), если архив не указан явно
    if (($sel -contains 'main') -and -not $ZipPath -and $ZipDir) {
        $mz = Find-ZipInDir (Get-ComponentDef 'main')
        if ($mz) { $script:ZipPath = $mz.FullName; Log "основное приложение из папки: $($mz.Name)" }
    }

    # 3) сначала дополнения (их сервисы остановятся и сразу поднимутся новыми при запуске обновлённого приложения), потом основное
    foreach ($d in $ComponentDefs) { if ($d.Key -ne 'main' -and ($sel -contains $d.Key)) { Update-Addon $d } }
    $mainResult = $null
    if ($sel -contains 'main') {
        $before = $script:exitCode
        Invoke-Update
        $mainResult = if ($script:exitCode -eq 2) { 'без изменений' } else { 'обновлено' }
    }

    # 4) итог
    Write-Host ''
    Log '--- итог ---'
    if ($mainResult) { Log "основное приложение: $mainResult" }
    foreach ($r in $script:addonResults) { $c = switch ($r.Status) { 'updated' { 'Green' } 'fail' { 'Red' } default { '' } }; Log ("{0}: {1}" -f (Get-ComponentDef $r.Key).Title, $r.Text) $c }
    $changed = @($script:addonResults | Where-Object { $_.Status -eq 'updated' }).Count
    if ($script:exitCode -eq 2 -and $changed -gt 0) { $script:exitCode = 0 }
    if ($changed -gt 0 -and -not ($sel -contains 'main')) { Log 'сервисы дополнений поднимет MaxVision (в течение минуты); если приложение закрыто — запустите его' }
}

try {
    if ($DownloadService) {
        if (-not $ArchiveOut) { throw 'Требуется путь к архиву (-ArchiveOut)' }
        $asset = Get-ComponentAsset (Get-ComponentDef $DownloadService)
        Save-ReleaseAsset $asset $ArchiveOut
    } else {
        $updateLock = [IO.File]::Open((Join-Path $Root '.maxvision-update.lock'),'OpenOrCreate','ReadWrite','None')
        # DataMaintenance holds the exclusive data lock when it repairs one add-on.
        $repair = $NoRestart -and $Force -and $Components -in @('cv','level','motion','video','voice') -and !$ZipPath -and !$ZipDir
        if ($repair) {
            $repair = $env:MV_MAINTENANCE_REPAIR -eq $Root
            if ($repair) {
                $parentId = (Get-CimInstance Win32_Process -Filter "ProcessId=$PID").ParentProcessId
                $parent = Get-Process -Id $parentId -ErrorAction Stop
                $repair = $parent.Path -eq (Join-Path $Root 'DataMaintenance.exe')
            }
        }
        if (!$repair -or (Test-Path -LiteralPath $transaction)) {
            $dataGuard = [IO.File]::Open((Join-Path $Root '.maxvision-data.lock'),'OpenOrCreate','Read','Read')
        }
        if (Test-Path -LiteralPath (Join-Path $Root '.maxvision-transfer.json')) {
            throw 'Обслуживание данных прервано. Завершите его через DataMaintenance.'
        }
        if (Test-Path -LiteralPath $transaction) {
            Log 'Прерванное обновление. Восстанавливаю прежнюю программу.' 'Yellow'
            Restore-Swap
            Log 'Прежняя версия возвращена. Для новой попытки запустите обновление повторно.'
            $script:exitCode = 1
        } else { Invoke-All }
    }
}
catch {
    Log ("ОШИБКА: " + $_.Exception.Message) 'Red'
    if ($script:swapped) {
        # сбой посреди замены: вернуть сохранённое, чтобы приложение не осталось без файлов
        try {
            Restore-Swap
            Log 'прежняя версия возвращена на место' 'Yellow'
        } catch { Log ("не удалось вернуть прежнюю версию: " + $_.Exception.Message + " — копия лежит в $backup") 'Red' }
    }
    $script:exitCode = 1
}
finally {
    if ($dataGuard) { $dataGuard.Dispose() }
    if ($updateLock) { $updateLock.Dispose() }
    Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
    if ($Elevated) { Write-Host ''; Read-Host '[update] Нажмите Enter, чтобы закрыть окно' | Out-Null }
}
exit $script:exitCode
