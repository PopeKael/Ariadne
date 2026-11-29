[CmdletBinding()]
param(
    [string]$Workspace,
    [string]$WorkspaceRoot = $(if ($env:ARIADNE_CODING_WORKSPACE_ROOT) { $env:ARIADNE_CODING_WORKSPACE_ROOT } else { 'F:\AriadneLab\agent-workspaces' }),
    [string]$RuntimeRoot = $(if ($env:ARIADNE_CODING_RUNTIME_ROOT) { $env:ARIADNE_CODING_RUNTIME_ROOT } else { '' }),
    [string]$InstalledWorkerRoot = $(if ($env:ARIADNE_QWEN_WORKER_ROOT) { $env:ARIADNE_QWEN_WORKER_ROOT } else { 'F:\AI\Ariadne-Agent-Worker' }),
    [string]$GuardScript = '',
    [string]$RuntimeDir,
    [string]$RunId = $env:ARIADNE_CODING_RUN_ID,
    [string]$NodeExecutable = 'node',
    [string]$Prompt,
    [string]$SystemPrompt,
    [string]$AppendSystemPrompt,
    [string[]]$ExcludeTools = @(),
    [string]$Model = 'qwen3.5:9b-q4_K_M',
    [ValidateRange(1024, 1048576)][int]$ContextTokens = 32768,
    [ValidateSet('text', 'json', 'stream-json')][string]$OutputFormat = 'text',
    [switch]$IncludePartialMessages,
    [switch]$Autonomous,
    [switch]$DebugMode,
    [switch]$Version
)

$ErrorActionPreference = 'Stop'
if ([string]::IsNullOrWhiteSpace($GuardScript)) {
    $GuardScript = if (-not [string]::IsNullOrWhiteSpace($env:ARIADNE_QWEN_GUARD_SCRIPT)) {
        $env:ARIADNE_QWEN_GUARD_SCRIPT
    } else {
        Join-Path $PSScriptRoot 'ariadne-qwen-pretool-guard.cjs'
    }
}
$workerRoot = $InstalledWorkerRoot
$qwenCli = Join-Path $workerRoot 'runtime\qwen-code-control\qwen-code\packages\cli\dist\index.js'
$qwenHome = Join-Path $workerRoot 'config\qwen-code'
$qwenRuntime = if (-not [string]::IsNullOrWhiteSpace($RuntimeRoot)) {
    [System.IO.Path]::GetFullPath($RuntimeRoot)
} else {
    Join-Path $workerRoot 'logs\qwen-code'
}
$qwenProfile = $null
$qwenRelayPayload = $null
$ollamaOut = Join-Path $qwenRuntime 'ollama-launch.stdout.log'
$ollamaErr = Join-Path $qwenRuntime 'ollama-launch.stderr.log'

if (-not (Test-Path -LiteralPath $qwenCli -PathType Leaf)) {
    throw "Qwen Code CLI is missing at '$qwenCli'."
}

$qwenArgs = @()
if ($Version) {
    $qwenArgs += '--version'
} else {
    if ([string]::IsNullOrWhiteSpace($Workspace)) {
        throw 'Supply -Workspace under the configured coding workspace root, or use -Version.'
    }
    if ($Autonomous -and [string]::IsNullOrWhiteSpace($Prompt)) {
        throw 'Autonomous mode requires a one-shot -Prompt; it will not start an unbounded interactive session.'
    }

    $allowedRoot = [System.IO.Path]::GetFullPath($WorkspaceRoot).TrimEnd('\')
    $workspacePath = [System.IO.Path]::GetFullPath($Workspace).TrimEnd('\')
    if (-not $workspacePath.StartsWith($allowedRoot + '\', [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "Workspace '$workspacePath' must be inside '$allowedRoot'."
    }

    if (-not (Test-Path -LiteralPath $workspacePath -PathType Container)) {
        New-Item -ItemType Directory -Force -Path $workspacePath | Out-Null
    }

    $endpointBase = if ($env:ARIADNE_OLLAMA_URL) { $env:ARIADNE_OLLAMA_URL.TrimEnd('/') } else { 'http://127.0.0.1:11434' }
    $qwenArgs += @(
        '--auth-type', 'openai',
        '--model', $Model,
        '--openai-api-key', 'ollama',
        '--openai-base-url', ($endpointBase + '/v1')
    )
    if ($Autonomous) {
        $qwenArgs += @('--approval-mode', 'yolo')
    } else {
        $qwenArgs += @('--approval-mode', 'default')
    }
    if ($DebugMode) { $qwenArgs += '--debug' }
    $qwenArgs += @('--output-format', $OutputFormat)
    if (-not [string]::IsNullOrWhiteSpace($SystemPrompt)) {
        $qwenArgs += @('--system-prompt', $SystemPrompt)
    }
    if (-not [string]::IsNullOrWhiteSpace($AppendSystemPrompt)) {
        $qwenArgs += @('--append-system-prompt', $AppendSystemPrompt)
    }
    foreach ($entry in $ExcludeTools) {
        foreach ($toolName in ($entry -split ',')) {
            if (-not [string]::IsNullOrWhiteSpace($toolName)) {
                $qwenArgs += @('--exclude-tools', $toolName.Trim())
            }
        }
    }
    if ($IncludePartialMessages) {
        if ($OutputFormat -ne 'stream-json') { throw '-IncludePartialMessages requires -OutputFormat stream-json.' }
        $qwenArgs += '--include-partial-messages'
    }
    if (-not [string]::IsNullOrWhiteSpace($Prompt)) {
        $qwenArgs += $Prompt
    }
}

$oldQwenHome = $env:QWEN_HOME
$oldQwenRuntime = $env:QWEN_RUNTIME_DIR
$oldAriadneVerifyToolSequence = $env:ARIADNE_QWEN_VERIFY_TOOL_SEQUENCE
$oldAriadneHomeContextTokens = $env:ARIADNE_HOME_CONTEXT_TOKENS
$oldAriadneOllamaAuditPath = $env:ARIADNE_OLLAMA_API_AUDIT_PATH
$oldQwenMaxOutputTokens = $env:QWEN_CODE_MAX_OUTPUT_TOKENS
$diagnosticPath = $null
$exitCode = 1
$locationPushed = $false
try {
    if (-not $Version) {
        $endpointBase = if ($env:ARIADNE_OLLAMA_URL) { $env:ARIADNE_OLLAMA_URL.TrimEnd('/') } else { 'http://127.0.0.1:11434' }
        $ollamaHealth = Invoke-RestMethod -Uri ($endpointBase + '/api/version') -TimeoutSec 3
        if ([string]::IsNullOrWhiteSpace([string]$ollamaHealth.version)) {
            throw "Ollama did not report a healthy version on $endpointBase."
        }

        if ([string]::IsNullOrWhiteSpace($RuntimeDir)) {
            $RuntimeDir = Join-Path (Join-Path $qwenRuntime 'sessions') ([guid]::NewGuid().ToString('N'))
        }
        $sessionRoot = [System.IO.Path]::GetFullPath((Join-Path $qwenRuntime 'sessions')).TrimEnd('\')
        $sessionRuntime = [System.IO.Path]::GetFullPath($RuntimeDir).TrimEnd('\')
        if (-not $sessionRuntime.StartsWith($sessionRoot + '\', [System.StringComparison]::OrdinalIgnoreCase)) {
            throw "RuntimeDir '$sessionRuntime' must be a child of '$sessionRoot'."
        }
        $env:QWEN_RUNTIME_DIR = $sessionRuntime
        New-Item -ItemType Directory -Force -Path $env:QWEN_RUNTIME_DIR | Out-Null
        $diagnosticPath = Join-Path $env:QWEN_RUNTIME_DIR 'ariadne-worker-lifecycle.jsonl'
        function Write-AriadneWorkerEvent([string]$Phase, [hashtable]$Fields = @{}) {
            $entry = @{ timestamp = [DateTime]::UtcNow.ToString('o'); phase = $Phase; process_id = $PID; powershell_pid = $PID; run_id = $RunId; chat_id = $env:ARIADNE_CHAT_ID; turn_id = $env:ARIADNE_TURN_ID; python_parent_pid = $env:ARIADNE_CODING_PARENT_PID } + $Fields
            [System.IO.File]::AppendAllText($diagnosticPath, (($entry | ConvertTo-Json -Compress -Depth 8) + "`n"), [System.Text.UTF8Encoding]::new($false))
        }
        $env:ARIADNE_OLLAMA_API_AUDIT_PATH = Join-Path $env:QWEN_RUNTIME_DIR 'ollama-api-boundary.jsonl'
        Write-AriadneWorkerEvent 'ollama-catalogue-check-started' @{
            model = $Model; context_tokens = $ContextTokens; endpoint = ($endpointBase + '/api/tags')
        }
        $ollamaTags = Invoke-RestMethod -Uri ($endpointBase + '/api/tags') -TimeoutSec 5
        $expectedModel = $Model.Trim()
        if ($expectedModel.EndsWith(':latest', [System.StringComparison]::OrdinalIgnoreCase)) {
            $expectedModel = $expectedModel.Substring(0, $expectedModel.Length - 7)
        }
        $matchingModels = @($ollamaTags.models | Where-Object {
            $catalogueName = [string]$_.name
            if ($catalogueName.EndsWith(':latest', [System.StringComparison]::OrdinalIgnoreCase)) {
                $catalogueName = $catalogueName.Substring(0, $catalogueName.Length - 7)
            }
            [string]::Equals($catalogueName, $expectedModel, [System.StringComparison]::OrdinalIgnoreCase)
        })
        $modelAvailable = $matchingModels.Count -gt 0
        Write-AriadneWorkerEvent 'ollama-catalogue-check-completed' @{
            requested_model = $Model; normalized_model = $expectedModel; available = $modelAvailable
            matched_names = @($matchingModels | ForEach-Object { [string]$_.name })
        }
        if (-not $modelAvailable) {
            throw "Required local Ollama model '$Model' is not available. The launcher will not download models."
        }

        New-Item -ItemType Directory -Force -Path $qwenRuntime | Out-Null
        $qwenProfile = Join-Path $qwenRuntime ('profiles\' + [guid]::NewGuid().ToString('N'))
        New-Item -ItemType Directory -Force -Path $qwenProfile | Out-Null
        if (Test-Path -LiteralPath $qwenHome -PathType Container) {
            Get-ChildItem -LiteralPath $qwenHome -Force | Copy-Item -Destination $qwenProfile -Recurse -Force
        }
        $settingsPath = Join-Path $qwenProfile 'settings.json'
        $settings = if (Test-Path -LiteralPath $settingsPath -PathType Leaf) {
            Get-Content -LiteralPath $settingsPath -Raw | ConvertFrom-Json
        } else { [pscustomobject]@{} }
        if ($null -eq $settings.generationConfig) {
            $settings | Add-Member -MemberType NoteProperty -Name generationConfig -Value ([pscustomobject]@{}) -Force
        }
        if ($null -eq $settings.model) {
            $settings | Add-Member -MemberType NoteProperty -Name model -Value ([pscustomobject]@{}) -Force
        }
        if ($null -eq $settings.model.generationConfig) {
            $settings.model | Add-Member -MemberType NoteProperty -Name generationConfig -Value ([pscustomobject]@{}) -Force
        }
        if ($null -eq $settings.memory) {
            $settings | Add-Member -MemberType NoteProperty -Name memory -Value ([pscustomobject]@{}) -Force
        }
        $settings.memory | Add-Member -MemberType NoteProperty -Name enableManagedAutoMemory -Value $false -Force
        $settings.memory | Add-Member -MemberType NoteProperty -Name enableManagedAutoDream -Value $false -Force
        $guardInvoker = Join-Path $workerRoot 'Invoke-AriadneQwenGuard.ps1'
        if (-not (Test-Path -LiteralPath $GuardScript -PathType Leaf)) {
            throw "The Ariadne Qwen workspace guard is missing at '$GuardScript'."
        }
        if (-not (Test-Path -LiteralPath $guardInvoker -PathType Leaf)) {
            throw "The hidden Ariadne Qwen guard launcher is missing at '$guardInvoker'."
        }
        if ($null -eq $settings.hooks) {
            $settings | Add-Member -MemberType NoteProperty -Name hooks -Value ([pscustomobject]@{}) -Force
        }
        $guardCommandTemplate = @'
$payloadPath = Join-Path ([System.IO.Path]::GetTempPath()) ("ariadne-qwen-guard-{0}-{1}.json" -f $PID, [guid]::NewGuid().ToString('N'))
$outputPath = "$payloadPath.stdout"
$errorPath = "$payloadPath.stderr"
try {
    [System.IO.File]::WriteAllText($payloadPath, [Console]::In.ReadToEnd(), [System.Text.UTF8Encoding]::new($false))
    $arguments = '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "__INVOKER__" -NodeExecutable "__NODE__" -GuardScript "__GUARD__" -Workspace "__WORKSPACE__" -PayloadPath "' + $payloadPath + '"'
    $process = Start-Process -FilePath "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" -ArgumentList $arguments -PassThru -Wait -WindowStyle Hidden -RedirectStandardOutput $outputPath -RedirectStandardError $errorPath
    if (Test-Path -LiteralPath $outputPath -PathType Leaf) { [Console]::Out.Write([System.IO.File]::ReadAllText($outputPath)) }
    if ($process.ExitCode -ne 0 -and (Test-Path -LiteralPath $errorPath -PathType Leaf)) { [Console]::Error.Write([System.IO.File]::ReadAllText($errorPath)) }
    exit $process.ExitCode
} finally {
    Remove-Item -LiteralPath $payloadPath, $outputPath, $errorPath -Force -ErrorAction SilentlyContinue
}
'@
        $guardCommand = $guardCommandTemplate.Replace('__INVOKER__', $guardInvoker).Replace('__NODE__', $NodeExecutable).Replace('__GUARD__', $GuardScript).Replace('__WORKSPACE__', $workspacePath)
        $guard = [pscustomobject]@{
            matcher = '*'
            sequential = $true
            hooks = @([pscustomobject]@{
                type = 'command'
                command = $guardCommand
                shell = 'powershell'
                timeout = 10
                name = 'Ariadne assigned-workspace guard'
            })
        }
        $priorPreToolHooks = @()
        if ($null -ne $settings.hooks.PreToolUse) {
            $priorPreToolHooks = @($settings.hooks.PreToolUse)
        }
        $settings.hooks | Add-Member -MemberType NoteProperty -Name PreToolUse -Value (@($priorPreToolHooks) + @($guard)) -Force
        $settings.model | Add-Member -MemberType NoteProperty -Name maxWallTimeSeconds -Value -1 -Force
        $contextWindowProperty = $settings.generationConfig.PSObject.Properties['contextWindowSize']
        if ($null -eq $contextWindowProperty) {
            $settings.generationConfig | Add-Member -MemberType NoteProperty -Name contextWindowSize -Value $ContextTokens
        } else {
            $contextWindowProperty.Value = $ContextTokens
        }
        $settings.model.generationConfig | Add-Member -MemberType NoteProperty -Name contextWindowSize -Value $ContextTokens -Force
        $modelSupportsThinking = $false
        try {
            $showBody = @{ model = $Model } | ConvertTo-Json -Compress
            $showResponse = Invoke-RestMethod -Uri ($endpointBase + '/api/show') -Method Post -ContentType 'application/json' -Body $showBody -TimeoutSec 5
            if ($null -ne $showResponse.capabilities -and ($showResponse.capabilities -contains 'thinking')) {
                $modelSupportsThinking = $true
            }
        } catch {
            $modelSupportsThinking = $false
        }
        $configuredReasoningEffort = if (-not [string]::IsNullOrWhiteSpace($env:ARIADNE_QWEN_REASONING_EFFORT)) {
            $env:ARIADNE_QWEN_REASONING_EFFORT.Trim()
        } else {
            'none'
        }
        if ($null -eq $settings.model.generationConfig.samplingParams) {
            $settings.model.generationConfig | Add-Member -MemberType NoteProperty -Name samplingParams -Value ([pscustomobject]@{}) -Force
        }
        if ($null -eq $settings.model.generationConfig.samplingParams.PSObject.Properties['temperature']) {
            $settings.model.generationConfig.samplingParams | Add-Member -MemberType NoteProperty -Name temperature -Value 0.2 -Force
        }
        if ($modelSupportsThinking -and $configuredReasoningEffort -ne 'default') {
            $settings.model.generationConfig.samplingParams | Add-Member -MemberType NoteProperty -Name reasoning_effort -Value $configuredReasoningEffort -Force
        }
        [System.IO.File]::WriteAllText($settingsPath, ($settings | ConvertTo-Json -Depth 30), [System.Text.UTF8Encoding]::new($false))
        $env:QWEN_HOME = $qwenProfile
        Write-AriadneWorkerEvent 'preflight-complete' @{
            model = $Model; context_tokens = $ContextTokens; workspace = $workspacePath
            node = $NodeExecutable; endpoint = ($endpointBase + '/v1'); guard = $GuardScript
            supports_thinking = $modelSupportsThinking
            reasoning_effort = $(if ($modelSupportsThinking) { $configuredReasoningEffort } else { $null })
        }
        $env:ARIADNE_QWEN_VERIFY_TOOL_SEQUENCE = '1'
        $env:ARIADNE_HOME_CONTEXT_TOKENS = [string]$ContextTokens
        if ([string]::IsNullOrWhiteSpace($env:QWEN_CODE_MAX_OUTPUT_TOKENS)) {
            $defaultOutputBudget = [Math]::Max(256, [Math]::Min(16384, $ContextTokens - [Math]::Max(1024, [Math]::Round($ContextTokens * 0.05))))
            $env:QWEN_CODE_MAX_OUTPUT_TOKENS = [string][int]$defaultOutputBudget
        }
        Push-Location -LiteralPath $workspacePath
        $locationPushed = $true
        Write-AriadneWorkerEvent 'qwen-cli-starting' @{ executable = $NodeExecutable; cli = $qwenCli; cwd = (Get-Location).Path }
    } else {
        $env:QWEN_HOME = $qwenHome
        $env:QWEN_RUNTIME_DIR = $qwenRuntime
    }
    $qwenOutput = Join-Path $env:QWEN_RUNTIME_DIR 'qwen-cli.stdout.log'
    $qwenError = Join-Path $env:QWEN_RUNTIME_DIR 'qwen-cli.stderr.log'
    Remove-Item -LiteralPath $qwenOutput, $qwenError -Force -ErrorAction SilentlyContinue
    function ConvertTo-WindowsCommandLineArgument([string]$Value) {
        $builder = [System.Text.StringBuilder]::new()
        [void]$builder.Append('"')
        $slashes = 0
        foreach ($character in $Value.ToCharArray()) {
            if ($character -eq '\') { $slashes++; continue }
            if ($character -eq '"') {
                [void]$builder.Append(('\' * (2 * $slashes + 1)))
                [void]$builder.Append('"')
                $slashes = 0
                continue
            }
            if ($slashes -gt 0) { [void]$builder.Append(('\' * $slashes)); $slashes = 0 }
            [void]$builder.Append($character)
        }
        if ($slashes -gt 0) { [void]$builder.Append(('\' * (2 * $slashes))) }
        [void]$builder.Append('"')
        return $builder.ToString()
    }
    function Flush-AriadneStreamFile(
        [string]$Path,
        [ref]$OffsetRef,
        [System.IO.TextWriter]$Writer,
        [switch]$Final
    ) {
        if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return }
        $stream = $null
        try {
            $share = [System.IO.FileShare]::ReadWrite -bor [System.IO.FileShare]::Delete
            $stream = New-Object System.IO.FileStream($Path, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, $share)
            $length = $stream.Length
            if ($length -le $OffsetRef.Value) { return }
            $toRead = [int]([Math]::Min(1048576L, $length - $OffsetRef.Value))
            [void]$stream.Seek($OffsetRef.Value, [System.IO.SeekOrigin]::Begin)
            $buffer = New-Object byte[] $toRead
            $read = $stream.Read($buffer, 0, $toRead)
            if ($read -le 0) { return }
            $consume = if ($Final) { $read } else { [Array]::LastIndexOf($buffer, [byte]10, $read - 1) + 1 }
            if ($consume -le 0) { return }
            $OffsetRef.Value += $consume
            $chunk = [System.Text.Encoding]::UTF8.GetString($buffer, 0, $consume)
            foreach ($line in ($chunk -split "\r?\n")) {
                if ($line.Length -gt 0) {
                    $Writer.WriteLine($line)
                }
            }
            $Writer.Flush()
        } catch [System.IO.IOException] {
            # Child may still be opening or rotating the file on this tick.
        } finally {
            if ($null -ne $stream) { $stream.Dispose() }
        }
    }
    $qwenWorkingDirectory = if ($Version) { (Get-Location).Path } else { $workspacePath }
    $qwenRelayStartedAt = $null
    $outOffset = 0L
    $errOffset = 0L
    if ($Version) {
        $versionArgs = @((ConvertTo-WindowsCommandLineArgument $qwenCli)) + @($qwenArgs | ForEach-Object { ConvertTo-WindowsCommandLineArgument ([string]$_) })
        $qwenProcess = Start-Process -FilePath $NodeExecutable -ArgumentList ($versionArgs -join ' ') -WorkingDirectory $qwenWorkingDirectory -PassThru -WindowStyle Hidden -RedirectStandardOutput $qwenOutput -RedirectStandardError $qwenError
        $qwenProcess.WaitForExit()
        $exitCode = $qwenProcess.ExitCode
    } else {
        $qwenRelay = Join-Path $workerRoot 'Invoke-AriadneQwenCli.cjs'
        if (-not (Test-Path -LiteralPath $qwenRelay -PathType Leaf)) {
            throw "Ariadne's Qwen process relay is missing at '$qwenRelay'."
        }
        $qwenRelayPayload = Join-Path $env:QWEN_RUNTIME_DIR ('qwen-cli-argv-' + [guid]::NewGuid().ToString('N') + '.json')
        $relayPayload = @{
            script = $qwenCli
            args = @($qwenArgs)
            cwd = $workspacePath
            log_path = $diagnosticPath
        } | ConvertTo-Json -Depth 8 -Compress
        [System.IO.File]::WriteAllText($qwenRelayPayload, $relayPayload, [System.Text.UTF8Encoding]::new($false))
        $relayArguments = @(
            (ConvertTo-WindowsCommandLineArgument $qwenRelay),
            (ConvertTo-WindowsCommandLineArgument $qwenRelayPayload)
        ) -join ' '
        $qwenProcess = Start-Process -FilePath $NodeExecutable -ArgumentList $relayArguments -WorkingDirectory $qwenWorkingDirectory -PassThru -WindowStyle Hidden -RedirectStandardOutput $qwenOutput -RedirectStandardError $qwenError
        $qwenRelayStartedAt = $qwenProcess.StartTime.ToUniversalTime().ToString('o')
        if ($null -ne $diagnosticPath) {
            Write-AriadneWorkerEvent 'qwen-relay-started' @{ relay_pid = $qwenProcess.Id; relay_started_at = $qwenRelayStartedAt; qwen_cli = $qwenCli; model = $Model; context_tokens = $ContextTokens; max_output_tokens = $env:QWEN_CODE_MAX_OUTPUT_TOKENS }
        }
        while (-not $qwenProcess.HasExited) {
            Flush-AriadneStreamFile -Path $qwenOutput -OffsetRef ([ref]$outOffset) -Writer ([Console]::Out)
            Flush-AriadneStreamFile -Path $qwenError -OffsetRef ([ref]$errOffset) -Writer ([Console]::Error)
            Start-Sleep -Milliseconds 150
        }
        $qwenProcess.WaitForExit()
        $exitCode = $qwenProcess.ExitCode
    }
    if ($null -ne $diagnosticPath) {
        $childEvents = @()
        if (Test-Path -LiteralPath $diagnosticPath -PathType Leaf) {
            $childEvents = @(Get-Content -LiteralPath $diagnosticPath | ForEach-Object { try { $_ | ConvertFrom-Json } catch { $null } } | Where-Object { $null -ne $_ })
        }
        $childStart = $childEvents | Where-Object phase -eq 'qwen-cli-child-started' | Select-Object -Last 1
        $childExit = $childEvents | Where-Object phase -eq 'qwen-cli-child-exited' | Select-Object -Last 1
        Write-AriadneWorkerEvent 'qwen-cli-exited' @{
            exit_code = $exitCode
            relay_pid = $qwenProcess.Id
            relay_started_at = $qwenRelayStartedAt
            relay_exited_at = [DateTime]::UtcNow.ToString('o')
            node_pid = if ($null -ne $childStart) { $childStart.node_pid } else { $null }
            node_started_at = if ($null -ne $childStart) { $childStart.timestamp } else { $null }
            node_exited_at = if ($null -ne $childExit) { $childExit.timestamp } else { $null }
            node_exit_code = if ($null -ne $childExit) { $childExit.exit_code } else { $null }
            model = $Model; context_tokens = $ContextTokens; max_output_tokens = $env:QWEN_CODE_MAX_OUTPUT_TOKENS
        }
    }
    Flush-AriadneStreamFile -Path $qwenOutput -OffsetRef ([ref]$outOffset) -Writer ([Console]::Out) -Final
    Flush-AriadneStreamFile -Path $qwenError -OffsetRef ([ref]$errOffset) -Writer ([Console]::Error) -Final
} catch {
    if ($null -ne $diagnosticPath) {
        Write-AriadneWorkerEvent 'launcher-error' @{ error_type = $_.Exception.GetType().FullName; error = $_.Exception.Message }
    }
    throw
} finally {
    if ($null -ne $qwenRelayPayload) {
        Remove-Item -LiteralPath $qwenRelayPayload -Force -ErrorAction SilentlyContinue
    }
    if ($locationPushed) {
        Pop-Location
    }
    if ($null -eq $oldQwenHome) { Remove-Item Env:QWEN_HOME -ErrorAction SilentlyContinue } else { $env:QWEN_HOME = $oldQwenHome }
    if ($null -eq $oldQwenRuntime) { Remove-Item Env:QWEN_RUNTIME_DIR -ErrorAction SilentlyContinue } else { $env:QWEN_RUNTIME_DIR = $oldQwenRuntime }
    if ($null -eq $oldAriadneVerifyToolSequence) { Remove-Item Env:ARIADNE_QWEN_VERIFY_TOOL_SEQUENCE -ErrorAction SilentlyContinue } else { $env:ARIADNE_QWEN_VERIFY_TOOL_SEQUENCE = $oldAriadneVerifyToolSequence }
    if ($null -eq $oldAriadneHomeContextTokens) { Remove-Item Env:ARIADNE_HOME_CONTEXT_TOKENS -ErrorAction SilentlyContinue } else { $env:ARIADNE_HOME_CONTEXT_TOKENS = $oldAriadneHomeContextTokens }
    if ($null -eq $oldAriadneOllamaAuditPath) { Remove-Item Env:ARIADNE_OLLAMA_API_AUDIT_PATH -ErrorAction SilentlyContinue } else { $env:ARIADNE_OLLAMA_API_AUDIT_PATH = $oldAriadneOllamaAuditPath }
    if ($null -eq $oldQwenMaxOutputTokens) { Remove-Item Env:QWEN_CODE_MAX_OUTPUT_TOKENS -ErrorAction SilentlyContinue } else { $env:QWEN_CODE_MAX_OUTPUT_TOKENS = $oldQwenMaxOutputTokens }
    if ($null -ne $qwenProfile -and (Test-Path -LiteralPath $qwenProfile -PathType Container)) {
        Remove-Item -LiteralPath $qwenProfile -Recurse -Force -ErrorAction SilentlyContinue
    }
}

exit $exitCode
