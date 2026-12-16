<#
.SYNOPSIS
    Renders docs/report.html and docs/presentation.html to the PDF deliverables in the project root
    with headless Microsoft Edge, then checks the page count (assignment limit: 10) and the page size.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\docs\build-pdfs.ps1
#>
[CmdletBinding()]
param([int]$MaxPages = 10)

$ErrorActionPreference = "Stop"
$Docs = $PSScriptRoot
$Root = Split-Path $Docs -Parent
$Python = Join-Path $Root ".venv\Scripts\python.exe"

$edge = @(
    "${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe",
    "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe",
    "$env:LOCALAPPDATA\Microsoft\Edge\Application\msedge.exe"
) | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $edge) { throw "Microsoft Edge (msedge.exe) was not found." }

$jobs = @(
    @{ Source = "report.html";       Target = "Group-1_Homework_III_Report.pdf" },
    @{ Source = "presentation.html"; Target = "Group-1_Homework_III_Presentation.pdf" }
)

# A throw-away browser profile, so a running Edge window is never touched.
$profileDir = Join-Path $env:TEMP ("seng315-pdf-" + [guid]::NewGuid().ToString("N"))
try {
    foreach ($job in $jobs) {
        $source = Join-Path $Docs $job.Source
        $target = Join-Path $Root $job.Target
        if (Test-Path $target) { Remove-Item $target -Force }
        $uri = ([Uri]$source).AbsoluteUri
        Write-Host "==> $($job.Source) -> $($job.Target)" -ForegroundColor Cyan
        $arguments = @(
            "--headless=new", "--disable-gpu", "--no-first-run", "--no-pdf-header-footer",
            "--run-all-compositor-stages-before-draw", "--virtual-time-budget=5000",
            "--user-data-dir=`"$profileDir`"", "--print-to-pdf=`"$target`"", "`"$uri`""
        )
        Start-Process -FilePath $edge -ArgumentList $arguments -Wait -WindowStyle Hidden
        for ($i = 0; $i -lt 40 -and -not (Test-Path $target); $i++) { Start-Sleep -Milliseconds 250 }
        if (-not (Test-Path $target)) { throw "Edge did not produce $target" }
    }
} finally {
    Remove-Item $profileDir -Recurse -Force -ErrorAction SilentlyContinue
}

if (-not (Test-Path $Python)) {
    Write-Warning "No .venv found: skipping the page-count check."
    return
}

$check = @'
import sys
from pypdf import PdfReader
limit = int(sys.argv[1])
failed = False
for path in sys.argv[2:]:
    reader = PdfReader(path)
    box = reader.pages[0].mediabox
    width_mm, height_mm = float(box.width) / 72 * 25.4, float(box.height) / 72 * 25.4
    pages = len(reader.pages)
    status = "OK" if pages <= limit else "TOO LONG"
    failed |= pages > limit
    print(f"  {path.split(chr(92))[-1]:<42} {pages:>2} pages  {width_mm:.0f} x {height_mm:.0f} mm  {status}")
sys.exit(1 if failed else 0)
'@
$targets = $jobs | ForEach-Object { Join-Path $Root $_.Target }
# Run from a file: Windows PowerShell 5.1 mangles quotes in inline `python -c` arguments.
$checkFile = Join-Path $env:TEMP "seng315-pdf-check.py"
Set-Content -Path $checkFile -Value $check -Encoding ASCII
try {
    & $Python $checkFile $MaxPages @targets
    $failed = $LASTEXITCODE -ne 0
} finally {
    Remove-Item $checkFile -Force -ErrorAction SilentlyContinue
}
if ($failed) { throw "A PDF exceeds $MaxPages pages." }
