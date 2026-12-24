<#
.SYNOPSIS
    Install the cn-academic-writing Agent Skill into Antigravity, Codex, a project workspace, or a custom directory.

.DESCRIPTION
    Copies skills\cn-academic-writing to the chosen target directory.
    When replacing an existing installation with -Force, any locally built data\books.db
    and references\*_index.md files are preserved unless -CleanData is specified.

.EXAMPLE
    .\install.ps1 -Target antigravity -DryRun
    .\install.ps1 -Target antigravity
    .\install.ps1 -Target antigravity -Force
    .\install.ps1 -Target codex
    .\install.ps1 -Target workspace -WorkspacePath "D:\Projects\my-repo"
    .\install.ps1 -Target custom -CustomPath "D:\my-skills\cn-academic-writing"
#>
[CmdletBinding()]
param(
    [ValidateSet('antigravity', 'codex', 'workspace', 'custom')]
    [string]$Target = 'antigravity',

    [string]$WorkspacePath = '',
    [string]$CustomPath = '',
    [switch]$Force,
    [switch]$CleanData,
    [switch]$DryRun
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$sourceDir = Join-Path $PSScriptRoot 'skills\cn-academic-writing'
if (-not (Test-Path -LiteralPath (Join-Path $sourceDir 'SKILL.md') -PathType Leaf)) {
    [Console]::Error.WriteLine("ERROR: Skill source not found at $sourceDir")
    exit 2
}

function Resolve-NormalizedPath {
    param([Parameter(Mandatory)][string]$RawPath)
    $psResolved = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($RawPath)
    $full = [System.IO.Path]::GetFullPath($psResolved)
    $root = [System.IO.Path]::GetPathRoot($full)
    if ($root -and $full.Length -gt $root.Length) {
        $full = $full.TrimEnd('\', '/')
    }
    return $full
}

switch ($Target) {
    'antigravity' {
        $destDir = Join-Path $env:USERPROFILE '.gemini\config\skills\cn-academic-writing'
    }
    'codex' {
        $destDir = Join-Path $env:USERPROFILE '.codex\skills\cn-academic-writing'
    }
    'workspace' {
        if ([string]::IsNullOrWhiteSpace($WorkspacePath)) {
            [Console]::Error.WriteLine('ERROR: -WorkspacePath is required when -Target workspace is used.')
            exit 2
        }
        $destDir = Join-Path $WorkspacePath '.agents\skills\cn-academic-writing'
    }
    'custom' {
        if ([string]::IsNullOrWhiteSpace($CustomPath)) {
            [Console]::Error.WriteLine('ERROR: -CustomPath is required when -Target custom is used.')
            exit 2
        }
        $destDir = $CustomPath
    }
}

$resolvedSource = Resolve-NormalizedPath (Resolve-Path -LiteralPath $sourceDir).Path
$resolvedDest = Resolve-NormalizedPath $destDir
$sourcePrefix = if ($resolvedSource.EndsWith('\')) { $resolvedSource } else { "$resolvedSource\" }
$destPrefix = if ($resolvedDest.EndsWith('\')) { $resolvedDest } else { "$resolvedDest\" }

if ($resolvedSource.Equals($resolvedDest, [System.StringComparison]::OrdinalIgnoreCase)) {
    [Console]::Error.WriteLine("ERROR: Destination cannot be the same directory as the skill source: $destDir")
    exit 2
}
if ($resolvedDest.StartsWith($sourcePrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
    [Console]::Error.WriteLine("ERROR: Destination cannot be inside the skill source directory: $destDir")
    exit 2
}
if ($resolvedSource.StartsWith($destPrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
    [Console]::Error.WriteLine("ERROR: Destination cannot be an ancestor of the skill source directory: $destDir")
    exit 2
}

$destDir = $resolvedDest

Write-Output "Source: $sourceDir"
Write-Output "Target: $destDir"

$existingDest = Get-Item -LiteralPath $destDir -Force -ErrorAction SilentlyContinue
if ($DryRun) {
    $exists = $null -ne $existingDest
    Write-Output "[DRY-RUN] Destination exists: $exists (Force=$Force, CleanData=$CleanData). No files modified."
    exit 0
}

if ($null -ne $existingDest -and -not $Force) {
    [Console]::Error.WriteLine("ERROR: Destination already exists: $destDir. Re-run with -Force to upgrade (local data/ and *_index.md are preserved unless -CleanData is set).")
    exit 1
}

$parentDir = Split-Path -Path $destDir -Parent
if ($parentDir -and -not (Test-Path -LiteralPath $parentDir -PathType Container)) {
    New-Item -ItemType Directory -Path $parentDir -Force | Out-Null
}

$stageParent = Join-Path $parentDir (".cn-academic-writing-stage-" + [Guid]::NewGuid().ToString('N').Substring(0, 8))
$stagePayload = Join-Path $stageParent 'payload'
New-Item -ItemType Directory -Path $stageParent -Force | Out-Null
try {
    Copy-Item -LiteralPath $sourceDir -Destination $stagePayload -Recurse -Force
    Get-ChildItem -LiteralPath $stagePayload -Directory -Recurse -Force -Filter '__pycache__' |
        Remove-Item -Recurse -Force
    Get-ChildItem -LiteralPath $stagePayload -Directory -Recurse -Force -Filter '.ruff_cache' |
        Remove-Item -Recurse -Force
    Get-ChildItem -LiteralPath $stagePayload -File -Recurse -Force |
        Where-Object { $_.Extension -in '.pyc', '.pyo' } |
        Remove-Item -Force

    if ($null -ne $existingDest -and -not $CleanData -and -not ($existingDest.Attributes -band [System.IO.FileAttributes]::ReparsePoint)) {
        $oldData = Join-Path $destDir 'data'
        if (Test-Path -LiteralPath $oldData -PathType Container) {
            Copy-Item -LiteralPath $oldData -Destination (Join-Path $stagePayload 'data') -Recurse -Force
        }
        $oldRefs = Join-Path $destDir 'references'
        if (Test-Path -LiteralPath $oldRefs -PathType Container) {
            $newRefs = Join-Path $stagePayload 'references'
            if (-not (Test-Path -LiteralPath $newRefs -PathType Container)) {
                New-Item -ItemType Directory -Path $newRefs -Force | Out-Null
            }
            Get-ChildItem -LiteralPath $oldRefs -File -Filter '*_index.md' | ForEach-Object {
                Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $newRefs $_.Name) -Force
            }
        }
    }

    if ($null -ne $existingDest) {
        if ($existingDest.Attributes -band [System.IO.FileAttributes]::ReparsePoint) {
            if ($existingDest.PSIsContainer) {
                [System.IO.Directory]::Delete($destDir)
            } else {
                [System.IO.File]::Delete($destDir)
            }
        } else {
            Remove-Item -LiteralPath $destDir -Recurse -Force
        }
    }

    Move-Item -LiteralPath $stagePayload -Destination $destDir
} finally {
    if (Test-Path -LiteralPath $stageParent) {
        Remove-Item -LiteralPath $stageParent -Recurse -Force
    }
}

Write-Output "Installed cn-academic-writing skill to: $destDir"
Write-Output "Next step (optional BYOB check): py -3 `"$destDir\scripts\query_books.py`" stats"
exit 0
