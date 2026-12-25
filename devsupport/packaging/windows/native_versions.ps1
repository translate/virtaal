# Dot-sourced by the build scripts: Get-NativeVersion NAME KEY gives a
# value from devsupport\packaging\native-versions.toml.

function Get-NativeVersion([string]$Name, [string]$Key) {
    $value = python (Join-Path $PSScriptRoot "..\native_versions.py") get $Name $Key
    if ($LASTEXITCODE -or -not $value) { throw "native-versions.toml has no $Name $Key" }
    $value
}
