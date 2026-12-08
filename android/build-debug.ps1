[CmdletBinding()]
param(
    [string]$Gradle = 'gradle.bat'
)

$ErrorActionPreference = 'Stop'
$gradleCommand = Get-Command $Gradle -CommandType Application -ErrorAction SilentlyContinue
if (-not $gradleCommand) {
    throw 'Gradle not found. Add Gradle 8.9 to PATH or pass -Gradle C:\path\to\gradle.bat.'
}

& $gradleCommand.Source -p $PSScriptRoot --no-daemon testDebugUnitTest lintDebug assembleDebug versionedDebugApk
if ($LASTEXITCODE -ne 0) {
    throw "Android build failed with exit code $LASTEXITCODE."
}

$apk = Get-ChildItem -LiteralPath (Join-Path $PSScriptRoot 'app\build\outputs\versioned-apk') -Filter '*.apk' -File
if (-not $apk) {
    throw 'Expected versioned debug APK was not generated.'
}

Write-Output "Debug APK: $($apk.FullName)"
