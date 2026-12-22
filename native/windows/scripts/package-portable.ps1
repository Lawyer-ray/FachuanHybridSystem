param(
    [ValidateSet("x64", "ARM64")]
    [string]$Platform = "x64",
    [string]$Version = "",
    [string]$OutDir = ""
)

$ErrorActionPreference = "Stop"
trap {
    [Console]::Error.WriteLine("package-portable failed: $_")
    exit 1
}

$WinRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$ShellProj = Join-Path $WinRoot "Fachuan.Shell\Fachuan.Shell.csproj"
$Rid = if ($Platform -eq "ARM64") { "win-arm64" } else { "win-x64" }

if ([string]::IsNullOrWhiteSpace($Version)) {
    [xml]$proj = Get-Content -LiteralPath $ShellProj -Raw
    $fromProj = @($proj.Project.PropertyGroup | ForEach-Object { $_.Version } | Where-Object { $_ } | Select-Object -First 1)
    if ($fromProj.Count -gt 0) { $Version = ([string]$fromProj[0]).Trim() }
}
if ([string]::IsNullOrWhiteSpace($Version)) {
    throw "Version is empty; set <Version> in $ShellProj or pass -Version"
}
if ($Version -notmatch '^\d+\.\d+\.\d+(\.\d+)?([-.+][0-9A-Za-z.-]+)?$') {
    throw "Invalid -Version '$Version' (expected semver like 1.2.0 or 1.2.0-rc.1)"
}
$NumericVersion = ($Version -split '[-+]')[0]
$FileVersion = if ($NumericVersion.Split('.').Count -ge 4) { $NumericVersion } else { "$NumericVersion.0" }
$AssemblyVersion = $FileVersion

if ([string]::IsNullOrWhiteSpace($OutDir)) {
    $OutDir = Join-Path $WinRoot "artifacts"
}
function Get-PeMachine([string]$Path) {
    $fs = [IO.File]::OpenRead($Path)
    try {
        $br = New-Object IO.BinaryReader($fs)
        $fs.Position = 0x3C; $pe = $br.ReadInt32(); $fs.Position = $pe + 4
        switch ($br.ReadUInt16()) {
            0xAA64 { 'arm64' } 0x8664 { 'x64' } 0x014C { 'x86' } default { 'unknown' }
        }
    } finally { $fs.Dispose() }
}
$ExpectedMachine = if ($Platform -eq 'ARM64') { 'arm64' } else { 'x64' }
$StageDir = Join-Path $OutDir "stage-$Rid"
$ZipPath = Join-Path $OutDir "FachuanCopilot-$Version-$Rid-portable.zip"
$ShaPath = "$ZipPath.sha256"

New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
if (Test-Path -LiteralPath $StageDir) { Remove-Item -LiteralPath $StageDir -Recurse -Force }

Write-Host "==> Publishing Fachuan.Shell ($Platform / $Rid / v$Version)"
dotnet publish $ShellProj `
    -c Release `
    -p:Platform=$Platform `
    -p:RuntimeIdentifier=$Rid `
    -p:Version=$Version `
    -p:FileVersion=$FileVersion `
    -p:AssemblyVersion=$AssemblyVersion `
    -p:DebugType=None `
    -p:DebugSymbols=false `
    -p:PublishReadyToRun=true `
    -p:WindowsAppSDKSelfContained=true `
    -p:SelfContained=true `
    -o $StageDir `
    --nologo

if ($LASTEXITCODE -ne 0) { throw "dotnet publish failed with exit code $LASTEXITCODE" }

$ExePath = Join-Path $StageDir "Fachuan.Shell.exe"
$RequiredFiles = @(
    "Fachuan.Shell.exe",
    "Fachuan.Shell.dll",
    "Fachuan.Core.dll"
)
foreach ($name in $RequiredFiles) {
    if (-not (Test-Path -LiteralPath (Join-Path $StageDir $name) -PathType Leaf)) {
        throw "Publish output missing required file: $name"
    }
}
# WinAppSDK .NET publishes Microsoft.Web.WebView2.Core.dll (and its projection) and skips
# WebView2Loader.dll (statically linked when using the WinRT projection), so only require the
# Core assemblies; Loader is checked if present.
$RequiredAnywhere = @("Microsoft.Web.WebView2.Core.dll", "Microsoft.Web.WebView2.Core.Projection.dll")
foreach ($name in $RequiredAnywhere) {
    if (-not (Get-ChildItem -LiteralPath $StageDir -Recurse -File -Filter $name | Select-Object -First 1)) {
        throw "Publish output missing required WebView2 file: $name"
    }
}
if (-not (Get-ChildItem -LiteralPath $StageDir -Filter "*.pri" -File | Select-Object -First 1)) {
    throw "Publish output missing PRI resources (*.pri)"
}
# EnableMsixTooling=true publishes the app PRI as resources.pri; framework PRIs (Microsoft.UI.pri etc.)
# can satisfy the generic *.pri check above and hide a missing app PRI (WASDK #6720).
foreach ($pri in @("resources.pri", "Microsoft.UI.pri", "Microsoft.UI.Xaml.Controls.pri")) {
    if (-not (Test-Path -LiteralPath (Join-Path $StageDir $pri) -PathType Leaf)) {
        throw "Publish output missing PRI: $pri"
    }
}
# Native PE architecture guard: a mixed-arch WebView2/XAML dll has shipped before (WASDK #4826).
# Only native PEs here: Microsoft.Web.WebView2.Core.Projection.dll is AnyCPU managed (PE 0x014C)
# and would false-fail on both x64/ARM64; WebView2 Common.targets copies native Core from
# runtimes/win-<arch>/native_uap/ by EffectivePlatform.
$NativeChecks = @("Fachuan.Shell.exe", "Microsoft.ui.xaml.dll", "Microsoft.WindowsAppRuntime.dll", "Microsoft.Web.WebView2.Core.dll")
foreach ($name in $NativeChecks) {
    $hit = Get-ChildItem -LiteralPath $StageDir -Recurse -File -Filter $name | Select-Object -First 1
    if (-not $hit) { throw "Publish output missing native file: $name" }
    $m = Get-PeMachine $hit.FullName
    if ($m -ne $ExpectedMachine) { throw "Wrong architecture for ${name}: got $m, expected $ExpectedMachine" }
}
if (-not (Get-ChildItem -LiteralPath $StageDir -Recurse -Filter "*.xbf" -File | Select-Object -First 1)) {
    # Expected with EnableMsixTooling=true: compiled XAML is embedded into resources.pri
    # (_SupportEmbedFileResources), so standalone .xbf files normally do not exist. Keep as info.
    Write-Host "Note: no standalone *.xbf (compiled XAML is embedded in resources.pri)"
}
$ExeInfo = (Get-Item -LiteralPath $ExePath).VersionInfo
$ActualFileVersion = "$($ExeInfo.FileVersion)".Trim()
if (-not $ActualFileVersion.StartsWith($NumericVersion)) {
    throw "Unexpected FileVersion '$ActualFileVersion' (expected $FileVersion)"
}
$ActualProductVersion = "$($ExeInfo.ProductVersion)".Trim()
if (-not $ActualProductVersion.StartsWith($NumericVersion)) {
    throw "Unexpected ProductVersion '$ActualProductVersion' (expected prefix $NumericVersion)"
}

# Keep the user-facing zip free of debug symbols and XML doc files; preserve config XML without a sibling binary.
Get-ChildItem -LiteralPath $StageDir -Recurse -File -Filter "*.pdb" | Remove-Item -Force
Get-ChildItem -LiteralPath $StageDir -Recurse -File -Filter "*.xml" | Where-Object {
    (Test-Path -LiteralPath (Join-Path $_.DirectoryName ($_.BaseName + ".dll"))) -or
    (Test-Path -LiteralPath (Join-Path $_.DirectoryName ($_.BaseName + ".exe")))
} | Remove-Item -Force

$LicensePath = Join-Path $WinRoot "..\..\LICENSE"
if (-not (Test-Path -LiteralPath $LicensePath -PathType Leaf)) {
    throw "Repository LICENSE not found: $LicensePath"
}
Copy-Item -LiteralPath $LicensePath -Destination (Join-Path $StageDir "LICENSE") -Force

if (Test-Path -LiteralPath $ZipPath) { Remove-Item -LiteralPath $ZipPath -Force }
Compress-Archive -Path (Join-Path $StageDir "*") -DestinationPath $ZipPath -CompressionLevel Optimal
if (-not (Test-Path -LiteralPath $ZipPath -PathType Leaf)) { throw "Portable zip was not created: $ZipPath" }
if ((Get-Item -LiteralPath $ZipPath).Length -le 0) { throw "Portable zip is empty: $ZipPath" }

$Hash = (Get-FileHash -LiteralPath $ZipPath -Algorithm SHA256).Hash.ToLowerInvariant()
$ShaLine = "$Hash  $(Split-Path -Leaf $ZipPath)"
$ExistingSha = if (Test-Path -LiteralPath $ShaPath -PathType Leaf) { Get-Content -LiteralPath $ShaPath -Raw } else { $null }
if ($ExistingSha -and $ExistingSha.Trim() -eq $ShaLine) {
    Write-Host "==> SHA256 unchanged: $ShaPath"
} else {
    $ShaLine | Set-Content -LiteralPath $ShaPath -Encoding ascii
}

Write-Host "==> Packaged: $ZipPath"
Write-Host "==> SHA256:   $Hash"

# Optional update manifest for the in-app manual "check for updates" (FACHUAN_UPDATE_MANIFEST_URL).
# Only emitted when FACHUAN_DOWNLOAD_BASE_URL is set (e.g. https://downloads.example.com/releases).
$DownloadBase = "$($env:FACHUAN_DOWNLOAD_BASE_URL)".Trim().TrimEnd('/')
if ($DownloadBase) {
    $Notes = if ($env:FACHUAN_RELEASE_NOTES) { "$($env:FACHUAN_RELEASE_NOTES)" } else { "" }
    $Manifest = [ordered]@{
        version = $Version
        notes   = $Notes
        assets  = [ordered]@{
            $Rid = [ordered]@{
                url    = "$DownloadBase/$(Split-Path -Leaf $ZipPath)"
                sha256 = $Hash
            }
        }
    }
    $ManifestPath = Join-Path $OutDir "latest-$Rid.json"
    $Manifest | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $ManifestPath -Encoding utf8
    Write-Host "==> Manifest: $ManifestPath"
}
exit 0
