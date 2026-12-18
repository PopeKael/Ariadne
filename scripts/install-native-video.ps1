param(
    [string]$InstallRoot = (Join-Path (Split-Path -Parent $PSScriptRoot) 'control-plane/runtime/video-lab'),
    [string]$SharedModels = 'D:/AI/Models/ComfyUI',
    [string]$Python = 'py'
)

$ErrorActionPreference = 'Stop'
if (Test-Path -LiteralPath $InstallRoot) {
    throw "Installation already exists at $InstallRoot. Choose a new empty location or preserve the existing installation."
}
foreach ($asset in @(
    'text_encoders/umt5_xxl_fp8_e4m3fn_scaled.safetensors',
    'vae/wan_2.1_vae.safetensors',
    'loras/wan2.2_i2v_lightx2v_4steps_lora_v1_high_noise.safetensors',
    'loras/wan2.2_i2v_lightx2v_4steps_lora_v1_low_noise.safetensors'
)) {
    if (-not (Test-Path -LiteralPath (Join-Path $SharedModels $asset) -PathType Leaf)) {
        throw "Missing shared model asset: $asset. See docs/native-video-lab.md."
    }
}
function Invoke-CheckedCommand {
    param([string]$Executable, [string[]]$Arguments)
    & $Executable @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Executable exited with code $LASTEXITCODE" }
}
New-Item -ItemType Directory -Path $InstallRoot | Out-Null
$InstallRoot = (Resolve-Path -LiteralPath $InstallRoot).Path
$comfy = Join-Path $InstallRoot 'ComfyUI'
Invoke-CheckedCommand git @('clone', '--no-checkout', 'https://github.com/Comfy-Org/ComfyUI.git', $comfy)
Invoke-CheckedCommand git @('-C', $comfy, 'checkout', '--detach', '989d93d0d968e704c589ce0146bb18c77f6b50cc')
$node = Join-Path $comfy 'custom_nodes/ComfyUI-GGUF'
Invoke-CheckedCommand git @('clone', '--no-checkout', 'https://github.com/city96/ComfyUI-GGUF.git', $node)
Invoke-CheckedCommand git @('-C', $node, 'checkout', '--detach', '6ea2651e7df66d7585f6ffee804b20e92fb38b8a')
$venv = Join-Path $InstallRoot 'venv-rocm10'
if ($Python -eq 'py') {
    Invoke-CheckedCommand $Python @('-3.12', '-m', 'venv', $venv)
} else {
    Invoke-CheckedCommand $Python @('-m', 'venv', $venv)
}
$interpreter = Join-Path $venv 'Scripts/python.exe'
Invoke-CheckedCommand $interpreter @('-m', 'pip', 'install', '--index-url', 'https://stable.repo.amd.com/rocm/whl-next/',
    'torch[device-gfx1101]==2.13.0+rocm10.0.0', 'torchvision[device-gfx1101]==0.28.0+rocm10.0.0',
    'torchaudio==2.11.0.2+rocm10.0.0')
$requirements = Join-Path (Split-Path -Parent $PSScriptRoot) 'control-plane/requirements-native-video.txt'
Invoke-CheckedCommand $interpreter @('-m', 'pip', 'install', '-r', $requirements)
Invoke-CheckedCommand $interpreter @('-m', 'pip', 'check')
$models = Join-Path $InstallRoot 'models/diffusion_models'
New-Item -ItemType Directory -Path $models -Force | Out-Null
$revision = '6c6717459277b9cd1f72579d78a0fd62a79e57dc'
$weights = @{
    'Wan2.2-I2V-A14B-HighNoise-Q4_K_M.gguf' = '836250abfaa3411694e2c9cf3a0cc18265329d5156d81aa116d5366b0f8f02e7'
    'Wan2.2-I2V-A14B-LowNoise-Q4_K_M.gguf' = 'e2f98d834af009d035c6b0918268f2eba0aa8a63025ce942277e2384d40b0866'
}
foreach ($name in $weights.Keys) {
    $target = Join-Path $models $name
    $partial = "$target.partial"
    $url = "https://huggingface.co/QuantStack/Wan2.2-I2V-A14B-GGUF/resolve/$revision/$name"
    Invoke-CheckedCommand curl.exe @('--fail', '--location', '--retry', '3', '--output', $partial, $url)
    $hash = (Get-FileHash -LiteralPath $partial -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($hash -ne $weights[$name]) { throw "Checksum mismatch for $name. Partial file retained." }
    Move-Item -LiteralPath $partial -Destination $target
}
$paths = @{
    video_lab = @{ base_path = $InstallRoot; diffusion_models = 'models/diffusion_models' }
    shared = @{ base_path = $SharedModels; diffusion_models = 'diffusion_models'; text_encoders = 'text_encoders'; vae = 'vae'; loras = 'loras' }
}
$paths | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath (Join-Path $InstallRoot 'extra-model-paths.yaml') -Encoding UTF8
Write-Host "Installed native video runtime at $InstallRoot. See docs/native-video-lab.md for validation and configuration."
