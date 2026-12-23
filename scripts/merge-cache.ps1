<#
.SYNOPSIS
  One-way "copy only what is missing" merge of a cache folder into another. Never overwrites,
  never deletes: a file that already exists in the destination is left as it is.

.DESCRIPTION
  Cache files are named by a hash of their inputs, so two PCs never disagree about what a name
  contains. After the caches moved out of OneDrive (MAP2STL_CACHE, MAP2STL_RUNS, MAP2STL_IMAGES)
  each PC keeps its own copy; run this to bring one into line with another.

  Plain files only. A SQLite or MBTiles store cannot be merged by copying the file.

.EXAMPLE
  # What would be added, without copying
  scripts\merge-cache.ps1 -Source D:\transfer\cache -Dest $env:MAP2STL_CACHE -List

.EXAMPLE
  # The two tile folders of a cache copy into the live images store
  scripts\merge-cache.ps1 -Source C:\Users\me\data\map2stl\cache -Images

.EXAMPLE
  scripts\merge-cache.ps1 -Source D:\transfer\runs -Dest $env:MAP2STL_RUNS
#>
[CmdletBinding()]
param(
  [Parameter(Mandatory)] [string] $Source,
  [string] $Dest,
  [switch] $Images,   # merge <Source>\roof_tiles and <Source>\tiles into $env:MAP2STL_IMAGES
  [switch] $List,     # report what would be added; copy nothing
  [int] $Threads = 4
)
$ErrorActionPreference = 'Stop'

function Merge-Folder([string] $from, [string] $to) {
  if (-not (Test-Path -LiteralPath $from)) { Write-Host "skip (missing): $from"; return }
  if ($to -and ((Resolve-Path -LiteralPath $from).Path -eq (Resolve-Path -LiteralPath $to -ErrorAction SilentlyContinue).Path)) {
    throw "Source and destination are the same folder: $from"
  }
  # /XC /XN /XO: skip files that differ in size/time in either direction, so an existing file
  # is never replaced. No /MIR or /PURGE: nothing is ever deleted.
  $flags = @('/E', '/XC', '/XN', '/XO', '/COPY:DAT', '/DCOPY:DAT', '/R:1', '/W:1', "/MT:$Threads", '/NP', '/NFL', '/NDL')
  if ($List) { $flags += '/L' }
  $out = & robocopy $from $to @flags
  $code = $LASTEXITCODE
  if ($code -ge 8) { $out | Select-Object -Last 15 | ForEach-Object { Write-Host $_ }; throw "robocopy failed ($code) for $from" }
  # Summary line: "Files :  Total  Copied  Skipped  Mismatch  FAILED  Extras"
  $added = 0; $skipped = 0
  foreach ($line in $out) {
    if ($line -match 'Files :\s+(\d+)\s+(\d+)\s+(\d+)') { $added = [int]$Matches[2]; $skipped = [int]$Matches[3]; break }
  }
  $verb = if ($List) { 'would add' } else { 'added' }
  Write-Host ("{0}: {1} {2}, {3} already present" -f $to, $verb, $added, $skipped)
}

if ($Images) {
  if (-not $env:MAP2STL_IMAGES) { throw 'MAP2STL_IMAGES is not set.' }
  Merge-Folder (Join-Path $Source 'roof_tiles') (Join-Path $env:MAP2STL_IMAGES 'roof_tiles')
  Merge-Folder (Join-Path $Source 'tiles') (Join-Path $env:MAP2STL_IMAGES 'tiles')
} else {
  if (-not $Dest) { throw 'Give -Dest (or use -Images).' }
  Merge-Folder $Source $Dest
}

$global:LASTEXITCODE = 0   # robocopy reports 1 for "files copied"; that is success here
