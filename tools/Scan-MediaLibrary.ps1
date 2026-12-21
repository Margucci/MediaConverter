<#
.SYNOPSIS
  Read-only metadata inventory of a media library using ffprobe.

.DESCRIPTION
  Walks -Path, runs ffprobe on every video file, and appends one JSON line per
  file to library-scan.jsonl in -OutDir. Nothing in the library is modified.
  The scan is resumable: stop it at any time (Ctrl+C) and run the same command
  again; files already recorded are skipped.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File "D:\!Media Converter\Scan-MediaLibrary.ps1" -Path M:\
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Path,
    [string]$OutDir = $(if ($PSScriptRoot) { Join-Path $PSScriptRoot 'library-scan' } else { Join-Path (Get-Location) 'library-scan' }),
    [int]$Threads = 4,
    [string]$Ffprobe = 'ffprobe',
    [int]$TimeoutSec = 180
)

$ErrorActionPreference = 'Stop'
$extensions = '.mkv', '.mp4', '.m4v', '.avi', '.mov', '.ts', '.m2ts', '.wmv', '.mpg', '.mpeg', '.webm', '.flv', '.vob', '.divx', '.ogm'

# Locate ffprobe: explicit path, PATH, or next to this script.
$probeCmd = Get-Command $Ffprobe -ErrorAction SilentlyContinue
if (-not $probeCmd -and $PSScriptRoot) { $probeCmd = Get-Command (Join-Path $PSScriptRoot 'ffprobe.exe') -ErrorAction SilentlyContinue }
if (-not $probeCmd) {
    Write-Host 'ffprobe was not found. Install it with:  winget install Gyan.FFmpeg' -ForegroundColor Red
    Write-Host 'Then open a new PowerShell window and run this script again, or pass -Ffprobe <full path to ffprobe.exe>.'
    exit 1
}
$probeExe = $probeCmd.Source
if (-not (Test-Path -LiteralPath $Path)) { Write-Host "Path not found: $Path" -ForegroundColor Red; exit 1 }

New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$outFile = Join-Path $OutDir 'library-scan.jsonl'
$doneFile = Join-Path $OutDir 'done.txt'
$utf8 = New-Object System.Text.UTF8Encoding($false)

$done = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
if (Test-Path -LiteralPath $doneFile) {
    foreach ($line in [System.IO.File]::ReadLines($doneFile, $utf8)) { [void]$done.Add($line) }
}
Write-Host "ffprobe: $probeExe"
Write-Host "Output:  $outFile"
Write-Host "Already recorded: $($done.Count) files. Scanning $Path ..."

$worker = {
    param($file, $size, $mtime, $exe, $timeoutSec)
    function Esc([string]$s) {
        $sb = New-Object System.Text.StringBuilder
        foreach ($c in $s.ToCharArray()) {
            $code = [int]$c
            if ($c -eq '"') { [void]$sb.Append('\"') }
            elseif ($c -eq '\') { [void]$sb.Append('\\') }
            elseif ($code -lt 32) { [void]$sb.AppendFormat('\u{0:x4}', $code) }
            else { [void]$sb.Append($c) }
        }
        $sb.ToString()
    }
    $head = '{"path":"' + (Esc $file) + '","size":' + $size + ',"mtime":"' + $mtime + '",'
    try {
        $psi = New-Object System.Diagnostics.ProcessStartInfo
        $psi.FileName = $exe
        $psi.Arguments = '-v error -show_format -show_streams -show_chapters -of json=compact=1 "' + $file + '"'
        $psi.UseShellExecute = $false
        $psi.CreateNoWindow = $true
        $psi.RedirectStandardOutput = $true
        $psi.RedirectStandardError = $true
        $psi.StandardOutputEncoding = [System.Text.Encoding]::UTF8
        $psi.StandardErrorEncoding = [System.Text.Encoding]::UTF8
        $p = [System.Diagnostics.Process]::Start($psi)
        $outTask = $p.StandardOutput.ReadToEndAsync()
        $errTask = $p.StandardError.ReadToEndAsync()
        if (-not $p.WaitForExit($timeoutSec * 1000)) {
            try { $p.Kill() } catch {}
            return $head + '"error":"ffprobe timed out"}'
        }
        $p.WaitForExit()
        $json = ($outTask.Result -replace '[\r\n]+', ' ').Trim()
        if ($p.ExitCode -ne 0 -or $json.Length -lt 2) {
            $msg = ($errTask.Result -replace '[\r\n]+', ' ').Trim()
            if ($msg.Length -gt 300) { $msg = $msg.Substring(0, 300) }
            return $head + '"error":"' + (Esc $msg) + '"}'
        }
        return $head + '"probe":' + $json + '}'
    } catch {
        return $head + '"error":"' + (Esc $_.Exception.Message) + '"}'
    }
}

$pool = [runspacefactory]::CreateRunspacePool(1, [Math]::Max(1, $Threads))
$pool.Open()
$writer = New-Object System.IO.StreamWriter($outFile, $true, $utf8)
$doneWriter = New-Object System.IO.StreamWriter($doneFile, $true, $utf8)
$pending = New-Object System.Collections.ArrayList
$script:written = 0
$script:errors = 0
$started = Get-Date

function Collect([bool]$waitAll) {
    do {
        for ($i = $pending.Count - 1; $i -ge 0; $i--) {
            $job = $pending[$i]
            if ($job.Handle.IsCompleted) {
                $line = $null
                try { $line = [string]($job.Shell.EndInvoke($job.Handle) | Select-Object -First 1) } catch { $line = $null }
                $job.Shell.Dispose()
                $pending.RemoveAt($i)
                if ($line) {
                    $writer.WriteLine($line); $doneWriter.WriteLine($job.File)
                    $script:written++
                    if ($line.Contains(',"error":"')) { $script:errors++ }
                }
            }
        }
        if ($waitAll -and $pending.Count -gt 0) { Start-Sleep -Milliseconds 50 }
    } while ($waitAll -and $pending.Count -gt 0)
}

$seen = 0
try {
    Get-ChildItem -LiteralPath $Path -Recurse -File -ErrorAction SilentlyContinue | ForEach-Object {
        if ($extensions -notcontains $_.Extension.ToLowerInvariant()) { return }
        $seen++
        if ($done.Contains($_.FullName)) { return }
        $shell = [powershell]::Create()
        $shell.RunspacePool = $pool
        [void]$shell.AddScript($worker).AddArgument($_.FullName).AddArgument($_.Length).AddArgument($_.LastWriteTimeUtc.ToString('o')).AddArgument($probeExe).AddArgument($TimeoutSec)
        [void]$pending.Add([pscustomobject]@{ Shell = $shell; Handle = $shell.BeginInvoke(); File = $_.FullName })
        while ($pending.Count -ge ($Threads * 2)) { Collect $false; if ($pending.Count -ge ($Threads * 2)) { Start-Sleep -Milliseconds 20 } }
        if ($script:written -gt 0 -and ($script:written % 200) -eq 0) {
            $writer.Flush(); $doneWriter.Flush()
            $rate = $script:written / [Math]::Max(1, ((Get-Date) - $started).TotalSeconds)
            Write-Host ("{0} video files seen, {1} probed this run ({2:N1}/s), {3} errors" -f $seen, $script:written, $rate, $script:errors)
        }
    }
    Collect $true
}
finally {
    $writer.Flush(); $writer.Dispose()
    $doneWriter.Flush(); $doneWriter.Dispose()
    $pool.Close(); $pool.Dispose()
}
Write-Host ("Finished. {0} video files found, {1} probed this run, {2} errors. Results: {3}" -f $seen, $script:written, $script:errors, $outFile) -ForegroundColor Green
