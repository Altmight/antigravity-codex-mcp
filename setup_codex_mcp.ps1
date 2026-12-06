param(
    [switch]$LegacyGlobalMcp,
    [switch]$WithRule,
    [switch]$ForceOverwriteRule
)

$ErrorActionPreference = "Stop"

$RepoDir = $PSScriptRoot
$GeminiConfigDir = Join-Path $env:USERPROFILE ".gemini\config"
$GlobalMcpConfigPath = Join-Path $GeminiConfigDir "mcp_config.json"
$ExampleMcpPath = Join-Path $RepoDir "examples\mcp_config.json"
$PluginSourceDir = Join-Path $RepoDir "plugin\codex-orchestrator"
$PluginTargetDir = Join-Path $GeminiConfigDir "plugins\codex-orchestrator"
$LegacyLooseSkillDir = Join-Path $GeminiConfigDir "skills\codex-orchestration"
$RunServerPath = (Join-Path $RepoDir "run_server.py") -replace '\\', '/'
$QueueSourcePath = Join-Path $RepoDir "codex_mcp\handoff_queue.py"

if (-not (Test-Path $PluginSourceDir)) {
    throw "Plugin source directory not found: $PluginSourceDir"
}

New-Item -ItemType Directory -Force -Path $GeminiConfigDir | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $GeminiConfigDir "plugins") | Out-Null

# 1. Sync Antigravity plugin bundle -> ~/.gemini/config/plugins/codex-orchestrator
# Update files in place without removing the root directory handle (Antigravity's file watcher
# or running MCP child processes may hold an open directory handle on Windows), while pruning
# stale files/directories that no longer exist in the source plugin bundle.
New-Item -ItemType Directory -Force -Path $PluginTargetDir | Out-Null
$PreservedRelPaths = [System.Collections.Generic.HashSet[string]]::new([System.StringComparer]::OrdinalIgnoreCase)
@("mcp_config.json", "scripts\handoff_queue.py") | ForEach-Object { [void]$PreservedRelPaths.Add($_) }
$SourceRelFiles = [System.Collections.Generic.HashSet[string]]::new([System.StringComparer]::OrdinalIgnoreCase)
Get-ChildItem -Path $PluginSourceDir -Recurse -File -Force | ForEach-Object {
    $rel = $_.FullName.Substring($PluginSourceDir.Length).TrimStart('\', '/')
    [void]$SourceRelFiles.Add($rel)
}
Get-ChildItem -Path $PluginTargetDir -Recurse -File -Force | ForEach-Object {
    $rel = $_.FullName.Substring($PluginTargetDir.Length).TrimStart('\', '/')
    if ((-not $SourceRelFiles.Contains($rel)) -and (-not $PreservedRelPaths.Contains($rel)) -and ($rel -notlike "*\__pycache__\*") -and ($rel -notlike "__pycache__\*")) {
        Remove-Item -Force $_.FullName
    }
}
Get-ChildItem -Path $PluginSourceDir -Force | ForEach-Object {
    Copy-Item -Path $_.FullName -Destination $PluginTargetDir -Recurse -Force
}
# Remove empty stale subdirectories (bottom-up) without touching the root directory handle
Get-ChildItem -Path $PluginTargetDir -Recurse -Directory -Force | Sort-Object { $_.FullName.Length } -Descending | ForEach-Object {
    if ((Get-ChildItem -Path $_.FullName -Force | Measure-Object).Count -eq 0) {
        Remove-Item -Force $_.FullName -ErrorAction SilentlyContinue
    }
}

# Bundle a standalone copy of handoff_queue.py alongside plugin scripts so the plugin works self-contained
Copy-Item -Force $QueueSourcePath (Join-Path $PluginTargetDir "scripts\handoff_queue.py")
Write-Host "[OK] Synced plugin bundle -> $PluginTargetDir"

# 2. Configure MCP server (bundled in plugin by default; or global with -LegacyGlobalMcp)
$PluginMcpPath = Join-Path $PluginTargetDir "mcp_config.json"
$UseLegacy = if ($LegacyGlobalMcp) { "1" } else { "0" }
$pyScript = @"
import json
from pathlib import Path

global_cfg_path = Path(r'$GlobalMcpConfigPath')
plugin_cfg_path = Path(r'$PluginMcpPath')
ex_path = Path(r'$ExampleMcpPath')
run_server = r'$RunServerPath'
use_legacy = ('$UseLegacy' == '1')

ex = json.loads(ex_path.read_text(encoding='utf-8'))
codex_entry = dict(ex['mcpServers']['codex'])
codex_entry['args'] = [run_server]
tools = dict(codex_entry.get('tools') or {})
tools['codex_handoff_queue'] = {'approval_mode': 'approve'}
codex_entry['tools'] = tools

if global_cfg_path.is_file():
    global_cfg = json.loads(global_cfg_path.read_text(encoding='utf-8'))
else:
    global_cfg = {}
global_cfg.setdefault('mcpServers', {})

if use_legacy:
    global_cfg['mcpServers']['codex'] = codex_entry
    if plugin_cfg_path.exists():
        plugin_cfg_path.unlink()
    global_cfg_path.write_text(json.dumps(global_cfg, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    print(f'[OK] Registered codex MCP globally -> {global_cfg_path}')
else:
    removed = global_cfg['mcpServers'].pop('codex', None) is not None
    global_cfg_path.write_text(json.dumps(global_cfg, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    plugin_cfg = {'mcpServers': {'codex': codex_entry}}
    plugin_cfg_path.write_text(json.dumps(plugin_cfg, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    print(f'[OK] Bundled codex MCP into plugin -> {plugin_cfg_path}')
    remaining = list(global_cfg['mcpServers'].keys())
    if removed:
        print(f'[OK] Removed duplicate codex entry from global {global_cfg_path} (remaining: {remaining})')
    else:
        print(f'[OK] Global {global_cfg_path} clean (servers: {remaining})')
"@
python -c $pyScript
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

# 3. Remove legacy loose codex-orchestration skill so plugin toggle exclusively controls visibility
if (Test-Path $LegacyLooseSkillDir) {
    Remove-Item -Recurse -Force $LegacyLooseSkillDir
    Write-Host "[OK] Migrated & removed loose skill -> $LegacyLooseSkillDir"
}

# 4. Detect legacy standalone global rule (NEVER auto-delete or silently overwrite user edits)
$RuleTargetDir = Join-Path $GeminiConfigDir "rules"
$LegacyGlobalRulePath = Join-Path $RuleTargetDir "codex-orchestrator.md"
if ($WithRule) {
    New-Item -ItemType Directory -Force -Path $RuleTargetDir | Out-Null
    if ((Test-Path $LegacyGlobalRulePath) -and (-not $ForceOverwriteRule)) {
        Write-Host "[WARN] Standalone rule already exists at $LegacyGlobalRulePath."
        Write-Host "       Skipped overwriting to preserve your custom edits (pass -ForceOverwriteRule to overwrite)."
        Write-Host "       Note: The plugin already bundles rules/AGENTS.md automatically when enabled."
    } else {
        Copy-Item -Force (Join-Path $RepoDir "examples\rules\codex-orchestrator.md") $LegacyGlobalRulePath
        Write-Host "[OK] Synced standalone rule -> $LegacyGlobalRulePath"
        Write-Host "[WARN] The plugin also bundles rules/AGENTS.md; review both files to avoid redundant rule text."
    }
} elseif (Test-Path $LegacyGlobalRulePath) {
    Write-Host "[WARN] Detected legacy global rule at $LegacyGlobalRulePath."
    Write-Host "       The codex-orchestrator plugin now bundles rules/AGENTS.md automatically when enabled."
    Write-Host "       Left your existing file untouched; review or remove it manually if you do not need both."
}

# 5. Run doctor check
Write-Host "`nRunning doctor check..."
python (Join-Path $RepoDir "run_server.py") --doctor
