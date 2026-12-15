param([switch]$Verify)
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$portable = $env:XYNC_SWAP_COMFY_DIR
if (-not $portable) { $portable = Join-Path $root '..\ComfyUI_windows_portable_nvidia\ComfyUI_windows_portable' }
$portable = [IO.Path]::GetFullPath($portable)
$comfy = Join-Path $portable 'ComfyUI'
$python = Join-Path $portable 'python_embeded\python.exe'
$runtime = Join-Path $root '.runtime'
$manifest = Get-Content (Join-Path $root 'models.json') -Raw | ConvertFrom-Json
$modelDir = Join-Path $comfy 'models'

function Receive-VerifiedFile($Url, $Partial, $Bytes, $Sha256) {
    $size = if (Test-Path -LiteralPath $Partial) { (Get-Item -LiteralPath $Partial).Length } else { 0 }
    if ($size -gt $Bytes) { throw "Partial file exceeds the expected size: $Partial" }
    if ($size -lt $Bytes) {
        curl.exe --fail --location --retry 3 --continue-at - --output $Partial $Url
        if ($LASTEXITCODE -ne 0) { throw "Download interrupted. Run Install.bat again to resume: $Partial" }
    }
    if ((Get-Item -LiteralPath $Partial).Length -ne $Bytes -or (Get-FileHash -LiteralPath $Partial).Hash -ne $Sha256) {
        throw "Checksum mismatch. Move the invalid download out of the way and run Install.bat again: $Partial"
    }
}

if ([Environment]::OSVersion.Version.Build -lt 17134) { throw 'Windows 10 version 1803 or newer is required.' }
Get-Command curl.exe, nvidia-smi.exe | Out-Null
$devices = nvidia-smi.exe --query-gpu=memory.total --format=csv,noheader,nounits
if ($LASTEXITCODE -ne 0) { throw 'An NVIDIA CUDA GPU with its driver installed is required.' }
$maxMiB = ($devices | ForEach-Object { if ($_ -match '^\d+$') { [int]$_ } } | Measure-Object -Maximum).Maximum
if ($maxMiB -lt 12000) { throw 'An NVIDIA GPU with at least 12 GB of VRAM is required.' }
if ($maxMiB -lt 24000) { Write-Warning 'The upstream workflow was tested on a 24 GB GPU. Start with 480 quality and a short clip.' }

if ($env:SWAP_FFMPEG_DIR) {
    foreach ($tool in @('ffmpeg.exe', 'ffprobe.exe')) {
        if (-not (Test-Path -LiteralPath (Join-Path $env:SWAP_FFMPEG_DIR $tool) -PathType Leaf)) {
            throw "$tool was not found in SWAP_FFMPEG_DIR."
        }
    }
} elseif (-not (Get-Command ffmpeg.exe -ErrorAction SilentlyContinue) -or -not (Get-Command ffprobe.exe -ErrorAction SilentlyContinue)) {
    if ((Get-Command winget.exe -ErrorAction SilentlyContinue) -and (Read-Host 'Install FFmpeg using winget? [y/N]') -eq 'y') {
        winget.exe install --id Gyan.FFmpeg --exact
        if ($LASTEXITCODE -ne 0) { throw 'FFmpeg installation failed.' }
        Write-Host 'Open Start Swap.bat in a new terminal so it picks up the updated PATH.'
    } else {
        throw 'Install FFmpeg and FFprobe, or set SWAP_FFMPEG_DIR to their bin folder.'
    }
}

$required = 1GB
if (-not (Test-Path -LiteralPath $python)) { $required += 9GB }
foreach ($model in $manifest) {
    $target = Join-Path $modelDir $model.path
    if (-not (Test-Path -LiteralPath $target)) {
        $partial = "$target.partial"
        $downloaded = if (Test-Path -LiteralPath $partial) { (Get-Item -LiteralPath $partial).Length } else { 0 }
        $required += [Math]::Max([long]0, [long]$model.bytes - $downloaded)
    }
}
$drive = [IO.DriveInfo]::new([IO.Path]::GetPathRoot($portable))
if ($drive.AvailableFreeSpace -lt $required) {
    throw ('Free at least {0:N1} GB on {1} for installation.' -f ($required / 1GB), $drive.Name)
}

New-Item -ItemType Directory -Force -Path $runtime | Out-Null
if (-not (Test-Path -LiteralPath $python)) {
    $extractor = (Get-Command tar.exe).Source
    if (Test-Path -LiteralPath $portable) { throw "The chosen portable path already exists without embedded Python: $portable" }
    $archive = Join-Path (Split-Path $portable) 'ComfyUI-v0.45.0-nvidia.7z.partial'
    New-Item -ItemType Directory -Force -Path (Split-Path $portable) | Out-Null
    Receive-VerifiedFile 'https://github.com/Comfy-Org/ComfyUI/releases/download/v0.45.0/ComfyUI_windows_portable_nvidia.7z' $archive 2071479423 '60c12e8c7af778047ad0413722dd3dc0f6ca773a41cbf5cb229ee9bc92c44a6f'
    $staging = Join-Path (Split-Path $portable) ('comfy-extract-' + [Guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $staging | Out-Null
    & $extractor -xf $archive -C $staging
    $extracted = Join-Path $staging 'ComfyUI_windows_portable'
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath (Join-Path $extracted 'python_embeded\python.exe'))) {
        throw "Could not extract ComfyUI Portable. Check $staging."
    }
    Move-Item -LiteralPath $extracted -Destination $portable
    Remove-Item -LiteralPath $staging
    Remove-Item -LiteralPath $archive
}
$versionFile = Join-Path $comfy 'comfyui_version.py'
if (-not (Test-Path -LiteralPath $versionFile) -or
    (Get-Content $versionFile -Raw) -notmatch '__version__\s*=\s*"([0-9.]+)"' -or
    [version]$Matches[1] -lt [version]'0.37.0') {
    throw 'ComfyUI 0.37.0 or newer is required.'
}

$relay = Join-Path $comfy 'custom_nodes\h3-relay'
if (-not (Test-Path -LiteralPath (Join-Path $relay '__init__.py'))) {
    Get-Command git.exe | Out-Null
    git.exe clone --branch v2.0.2 --depth 1 https://github.com/akatz-ai/h3-relay.git $relay
    if ($LASTEXITCODE -ne 0) { throw 'Could not install H3 Relay v2.0.2.' }
}
$relayVersion = Join-Path $relay 'pyproject.toml'
if (-not (Test-Path -LiteralPath $relayVersion) -or (Get-Content $relayVersion -Raw) -notmatch '(?m)^version\s*=\s*"2\.0\.\d+"') {
    throw "H3 Relay 2.0.x is required. Check the existing node pack at $relay."
}
$requirements = Join-Path $relay 'requirements.txt'
if (Test-Path -LiteralPath $requirements) {
    & $python -s -m pip install -r $requirements
    if ($LASTEXITCODE -ne 0) { throw 'Could not install the H3 Relay dependencies.' }
}

$verifiedPath = Join-Path $runtime 'verified-models.json'
$verified = @{}
if (-not $Verify -and (Test-Path -LiteralPath $verifiedPath)) {
    foreach ($entry in @(Get-Content $verifiedPath -Raw | ConvertFrom-Json)) {
        if ($entry) { $verified[$entry.path] = $entry }
    }
}
$checked = foreach ($model in $manifest) {
    $target = Join-Path $modelDir $model.path
    $overlay = Join-Path (Join-Path $runtime 'models') $model.path
    if ((Test-Path -LiteralPath $overlay) -or (Test-Path -LiteralPath "$overlay.partial")) { $target = $overlay }
    if (Test-Path -LiteralPath $target) {
        $file = Get-Item -LiteralPath $target
        $saved = $verified[$target]
        $unchanged = $saved -and $saved.ticks -eq $file.LastWriteTimeUtc.Ticks.ToString() -and $saved.sha256 -eq $model.sha256
        if (-not $unchanged) { Write-Host "Checking $($model.path)" }
        if ($file.Length -ne $model.bytes -or (-not $unchanged -and (Get-FileHash -LiteralPath $target).Hash -ne $model.sha256)) {
            if ($target -eq $overlay) { throw "Move the invalid app-local file out of the model folder and run Install.bat again: $target" }
            Write-Warning "The shared file differs from the upstream weight. Swap will use a verified app-local copy: $target"
            $target = $overlay
        }
    }
    if (-not (Test-Path -LiteralPath $target)) {
        $partial = "$target.partial"
        $downloaded = if (Test-Path -LiteralPath $partial) { (Get-Item -LiteralPath $partial).Length } else { 0 }
        $targetDrive = [IO.DriveInfo]::new([IO.Path]::GetPathRoot($target))
        if ($targetDrive.AvailableFreeSpace -lt [Math]::Max([long]0, [long]$model.bytes - $downloaded) + 1GB) {
            throw "Not enough space for $target. Free more disk space and run Install.bat again."
        }
        New-Item -ItemType Directory -Force -Path (Split-Path $target) | Out-Null
        Write-Host "Downloading $($model.path)"
        Receive-VerifiedFile $model.url $partial $model.bytes $model.sha256
        Move-Item -LiteralPath $partial -Destination $target
        $file = Get-Item -LiteralPath $target
    }
    @{ path = $target; ticks = $file.LastWriteTimeUtc.Ticks.ToString(); sha256 = $model.sha256 }
}
ConvertTo-Json -InputObject @($checked) | Set-Content -LiteralPath $verifiedPath -Encoding UTF8
Write-Host 'Xync-swap-character is installed. Open Start Swap.bat.' -ForegroundColor Green

