# Explicit experimental setup; no admin privileges, no WSL installation.
param([switch]$Disable)
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$profile = 'inkling_neutral_experiment'
$configPath = Join-Path $root 'config.json'
if (Get-Process -Name TheLastConnection,TheLastConnectionGame -ErrorAction SilentlyContinue) {
    throw 'Close the game and launcher before changing the model.'
}
$config = if (Test-Path $configPath) { Get-Content -Raw -LiteralPath $configPath | ConvertFrom-Json } else { [pscustomobject]@{} }
if ($null -eq $config -or $config -isnot [pscustomobject]) { throw 'config.json must contain a JSON object' }
function Save-Config {
    $tmp = "$configPath.inkling.tmp"
    [IO.File]::WriteAllText($tmp, ($config | ConvertTo-Json -Depth 50), [Text.UTF8Encoding]::new($false))
    if (Test-Path $configPath) { [IO.File]::Replace($tmp, $configPath, "$configPath.inkling.bak") }
    else { [IO.File]::Move($tmp, $configPath) }
}
if ($Disable) {
    if ($config.dialogue_profile -eq $profile) {
        if ($config.PSObject.Properties['inkling_previous_dialogue_profile']) {
            $previous = $config.inkling_previous_dialogue_profile
            if ($null -eq $previous) { $config.PSObject.Properties.Remove('dialogue_profile') }
            else { $config | Add-Member -NotePropertyName dialogue_profile -NotePropertyValue $previous -Force }
            $config.PSObject.Properties.Remove('inkling_previous_dialogue_profile')
        } else { $config.PSObject.Properties.Remove('dialogue_profile') }
        Save-Config
    }
    Write-Host 'Previous dialogue profile restored. No model, save or voice data deleted.'
    exit 0
}
if (!(Test-Path (Join-Path $root 'runtime/inkling/vulkan/llama-server.exe'))) {
    throw 'The experimental Windows runtime is missing. Use the separate Inkling test package.'
}
$answer = Read-Host 'Enable experimental Inkling (8.49 GB model download if missing, slower fallback not automatic)? Type YES to continue'
if ($answer -cne 'YES') { Write-Host 'Cancelled. No settings changed.'; exit 0 }
$models = Join-Path $root 'models'
New-Item -ItemType Directory -Force -Path $models | Out-Null
$name = 'Inkling-2-Mini-UD-IQ2_XXS.gguf'
$model = Join-Path $models $name
$partial = "$model.part"
$sha = '2f953a44281cf861b19ccfdb2ce65f7648e1e92bda4af3729893604fd907c544'
$url = "https://huggingface.co/unsloth/Inkling-2-Mini-GGUF/resolve/19bf97a/$name"
if (!(Test-Path -LiteralPath $model -PathType Leaf)) {
    $drive = [IO.DriveInfo]::new([IO.Path]::GetPathRoot($root))
    $existing = if (Test-Path $partial) { (Get-Item $partial).Length } else { 0 }
    if ($drive.AvailableFreeSpace + $existing -lt 9500000000) { throw 'Allow at least 9.5 GB free on the game drive.' }
    & curl.exe --fail --location --proto '=https' --proto-redir '=https' --retry 3 --continue-at - --output $partial $url
    if ($LASTEXITCODE -ne 0) { throw 'Download interrupted; run setup again to resume.' }
    if ((Get-FileHash $partial -Algorithm SHA256).Hash.ToLowerInvariant() -ne $sha) {
        throw 'Inkling checksum mismatch. Remove only the .part file and retry. Existing settings unchanged.'
    }
    Move-Item -LiteralPath $partial -Destination $model
} elseif ((Get-FileHash $model -Algorithm SHA256).Hash.ToLowerInvariant() -ne $sha) {
    throw 'Existing Inkling model does not match the pinned tested model; settings unchanged.'
}
if ($config.dialogue_profile -ne $profile) {
    $config | Add-Member -NotePropertyName inkling_previous_dialogue_profile -NotePropertyValue $config.dialogue_profile -Force
}
$config | Add-Member -NotePropertyName inkling_model_path -NotePropertyValue $model -Force
$config | Add-Member -NotePropertyName dialogue_profile -NotePropertyValue $profile -Force
Save-Config
Write-Host 'Inkling selected. Your original Qwen path, acceleration preference, voice settings and saves were preserved.'
Write-Host 'Start a fresh session. To restore the previous profile, run this script with -Disable.'
