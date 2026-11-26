param([switch]$Apply, [string]$ManifestPath = 'docs/cleanup_manifest.json')

# Default: validate and preview. File deletion needs the explicit -Apply switch.
# No wildcard deletion, recursive deletion, shell composition or model changes.
$ErrorActionPreference = 'Stop'
$taskWorkspace = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$taskBoundary = $taskWorkspace.TrimEnd('\') + '\'
$taskManifestPath = [System.IO.Path]::GetFullPath((Join-Path $taskWorkspace $ManifestPath))
if (-not $taskManifestPath.StartsWith($taskBoundary, [System.StringComparison]::OrdinalIgnoreCase)) {
    throw 'Cleanup manifest must be inside the workspace.'
}
$taskManifest = Get-Content -LiteralPath $taskManifestPath -Encoding UTF8 -Raw | ConvertFrom-Json

function Get-CheckedCleanupPath([string]$RelativePath) {
    if ([System.IO.Path]::IsPathRooted($RelativePath)) { throw "Expected a relative path: $RelativePath" }
    $taskAbsolute = [System.IO.Path]::GetFullPath((Join-Path $taskWorkspace $RelativePath))
    if (-not $taskAbsolute.StartsWith($taskBoundary, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "Target leaves workspace: $RelativePath"
    }
    $taskParent = [System.IO.DirectoryInfo]([System.IO.Path]::GetDirectoryName($taskAbsolute))
    while ($taskParent -and $taskParent.FullName -ne $taskWorkspace) {
        if ($taskParent.Exists -and ($taskParent.Attributes -band [System.IO.FileAttributes]::ReparsePoint)) {
            throw "Linked parent is not permitted: $RelativePath"
        }
        $taskParent = $taskParent.Parent
    }
    if (Test-Path -LiteralPath $taskAbsolute) {
        $taskResolved = (Resolve-Path -LiteralPath $taskAbsolute).Path
        if (-not $taskResolved.StartsWith($taskBoundary, [System.StringComparison]::OrdinalIgnoreCase)) {
            throw "Resolved target leaves workspace: $RelativePath"
        }
        $taskItem = Get-Item -LiteralPath $taskResolved
        if ($taskItem.PSIsContainer -or ($taskItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint)) {
            throw "Expected an ordinary file: $RelativePath"
        }
    }
    return $taskAbsolute
}

function Test-ProtectedCleanupFiles {
    foreach ($taskProperty in $taskManifest.protected_sha256.PSObject.Properties) {
        $taskProtectedPath = Get-CheckedCleanupPath $taskProperty.Name
        if (-not (Test-Path -LiteralPath $taskProtectedPath -PathType Leaf)) {
            throw "Protected file missing: $($taskProperty.Name)"
        }
        if ((Get-FileHash -LiteralPath $taskProtectedPath -Algorithm SHA256).Hash.ToLowerInvariant() -ne $taskProperty.Value) {
            throw "Protected file changed since audit; refresh the review: $($taskProperty.Name)"
        }
    }
    foreach ($taskReference in $taskManifest.required_existing_paths) {
        $taskReferencePath = Get-CheckedCleanupPath $taskReference
        if (-not (Test-Path -LiteralPath $taskReferencePath -PathType Leaf)) {
            throw "Required local reference missing: $taskReference"
        }
    }
}

# Validate the entire manifest before the first mutation.
Test-ProtectedCleanupFiles
$taskTargets = @()
foreach ($taskEntry in $taskManifest.files) {
    $taskTarget = Get-CheckedCleanupPath $taskEntry.path
    if ($taskManifest.protected_sha256.PSObject.Properties.Name -contains $taskEntry.path) {
        throw "Deletion plan overlaps protected files: $($taskEntry.path)"
    }
    if (-not (Test-Path -LiteralPath $taskTarget -PathType Leaf)) {
        if ($taskManifest.status -eq 'APPLIED') { continue }
        throw "Reviewed target missing: $($taskEntry.path)"
    }
    if ((Get-FileHash -LiteralPath $taskTarget -Algorithm SHA256).Hash.ToLowerInvariant() -ne $taskEntry.sha256) {
        throw "Reviewed target changed: $($taskEntry.path)"
    }
    $taskTargets += $taskTarget
}
Write-Output "Verified $($taskTargets.Count) files; $($taskManifest.planned_bytes) bytes."
if (-not $Apply) {
    foreach ($taskEntry in $taskManifest.files) { Write-Output "$($taskEntry.path) : $($taskEntry.reason)" }
    Write-Output 'Preview only; no files were deleted. Use -Apply after reviewing the manifest.'
    exit 0
}

$taskDeleted = 0
try {
    foreach ($taskTarget in $taskTargets) {
        Remove-Item -LiteralPath $taskTarget -Force -ErrorAction Stop
        $taskDeleted++
    }
    Test-ProtectedCleanupFiles
    $taskManifest.status = 'APPLIED'
    $taskManifest.deleted_file_count = $taskManifest.planned_file_count
} catch {
    $taskManifest.status = 'APPLICATION_FAILED_OR_PARTIAL'
    $taskManifest.deleted_file_count = $taskDeleted
    $taskManifest | ConvertTo-Json -Depth 14 | Set-Content -LiteralPath $taskManifestPath -Encoding UTF8
    throw
}
$taskManifest | ConvertTo-Json -Depth 14 | Set-Content -LiteralPath $taskManifestPath -Encoding UTF8
Write-Output "Deleted $taskDeleted files. Protected hashes and local references verified."
& git -C $taskWorkspace status --short
