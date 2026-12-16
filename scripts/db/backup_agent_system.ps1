<#
.SYNOPSIS
    Schema-scoped backup and verification for the NEXUS `agent_system` schema.

.DESCRIPTION
    Creates a custom-format PostgreSQL dump scoped strictly to `agent_system`
    (`pg_dump --schema=agent_system --format=custom`) and verifies the archive
    contents with `pg_restore --list`.

    WARNING: Schema-scoped exports DO NOT replace a full Supabase project backup.
    Always verify a full Supabase Dashboard backup/snapshot before migrations.
    Never commit backup files or connection strings to Git.
#>

[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$DatabaseUrl,

    [Parameter(Mandatory = $false)]
    [string]$OutputDir = "backups"
)

$ErrorActionPreference = "Stop"

Write-Warning "Schema-scoped pg_dump (--schema=agent_system) DOES NOT replace a full Supabase project backup."

if (-not (Test-Path -Path $OutputDir)) {
    New-Item -ItemType Directory -Path $OutputDir | Out-Null
}

$timestamp = Get-Date -Format "yyyyMMdd_HHmmss"
$dumpFile = Join-Path $OutputDir "agent_system_$timestamp.dump"

Write-Host "Creating schema-scoped backup: $dumpFile"
& pg_dump --dbname="$DatabaseUrl" --schema=agent_system --format=custom --no-owner --no-privileges --file="$dumpFile"
if ($LASTEXITCODE -ne 0) {
    throw "pg_dump failed with exit code $LASTEXITCODE"
}

Write-Host "Verifying backup archive integrity via pg_restore --list..."
$toc = & pg_restore --list "$dumpFile"
if ($LASTEXITCODE -ne 0) {
    throw "pg_restore --list verification failed with exit code $LASTEXITCODE"
}

$lineCount = ($toc | Measure-Object -Line).Lines
Write-Host "Backup verified successfully ($lineCount archive entries): $dumpFile"
