param(
    [ValidateSet("x64", "ARM64")]
    [string]$Platform = "x64",
    [string]$Version = "1.1.0",
    [string]$OutDir = ""
)

$ErrorActionPreference = "Stop"
$WinRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
$ShellProj = Join-Path $WinRoot "Fachuan.Shell\Fachuan.Shell.csproj"
$Rid = if ($Platform -eq "ARM64") { "win-arm64" } else { "win-x64" }

if ([string]::IsNullOrWhiteSpace($OutDir)) {
    $OutDir = Join-Path $WinRoot "artifacts"
}
$StageDir = Join-Path $OutDir "stage-$Rid"
$ZipPath = Join-Path $OutDir "FachuanCopilot-$Version-$Rid-portable.zip"
$ShaPath = "$ZipPath.sha256"

New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
if (Test-Path $StageDir) { Remove-Item -Recurse -Force $StageDir }

Write-Host "==> Publishing Fachuan.Shell ($Platform / $Rid / v$Version)"
dotnet publish $ShellProj `
    -c Release `
    -p:Platform=$Platform `
    -p:RuntimeIdentifier=$Rid `
    -p:Version=$Version `
    -p:WindowsAppSDKSelfContained=true `
    -p:SelfContained=true `
    -o $StageDir `
    --nologo

if ($LASTEXITCODE -ne 0) { throw "dotnet publish failed with exit code $LASTEXITCODE" }

if (Test-Path $ZipPath) { Remove-Item -Force $ZipPath }
Compress-Archive -Path (Join-Path $StageDir "*") -DestinationPath $ZipPath -CompressionLevel Optimal
$Hash = (Get-FileHash -Path $ZipPath -Algorithm SHA256).Hash.ToLowerInvariant()
"$Hash  $(Split-Path -Leaf $ZipPath)" | Set-Content -Path $ShaPath -Encoding ascii

Write-Host "==> Packaged: $ZipPath"
Write-Host "==> SHA256:   $Hash"
