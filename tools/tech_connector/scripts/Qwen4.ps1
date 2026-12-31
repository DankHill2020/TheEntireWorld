param(
    [ValidateSet('start','stop','status','watch')][string]$Action = 'start',
    [ValidateRange(1,40)][int]$CpuMoe = 30,
    [ValidateSet(4096,8192,16384,32768)][int]$Context = 4096,
    [ValidateRange(4096,16000)][int]$ResidentMiB = 13312,
    [int]$WatchId = 0,
    [ValidateRange(0,4)][int]$ContextCheckpoints = 0,
    [switch]$AllowSharedOffload,
    [switch]$SharedDesktop,
    [switch]$Classic
)
$ErrorActionPreference = 'Stop'
$folder = Join-Path $PSScriptRoot 'llama-b13171'
$exe = Join-Path $folder 'llama-server.exe'
$model = Join-Path $PSScriptRoot 'Qwen4-35B-A3B-UD-IQ3_XXS-00001-of-00002.gguf'
$part2 = Join-Path $PSScriptRoot 'Qwen4-35B-A3B-UD-IQ3_XXS-00002-of-00002.gguf'
$log = Join-Path $PSScriptRoot 'server.log'
$state = Join-Path $PSScriptRoot 'worker.json'
$worker = $null
if (Test-Path -LiteralPath $state) {
    $saved = Get-Content -LiteralPath $state -Raw | ConvertFrom-Json
    $candidate = Get-Process -Id ([int]$saved.id) -ErrorAction SilentlyContinue
    if ($candidate -and $candidate.Path -eq $exe -and $candidate.StartTime.ToUniversalTime().Ticks.ToString() -eq $saved.start) {
        $worker = $candidate
    }
}
if ($Action -eq 'watch') {
    # Only adjust the child launched by this installation. The handle and
    # creation timestamp prevent a reused PID from retargeting the monitor.
    if (!$worker -or $WatchId -ne $worker.Id -or !$saved.automatic) { return }
    . (Join-Path $PSScriptRoot 'Qwen4Profile.ps1')
    # Older state files did not retain the requested cap. Never guess a
    # larger value for a worker that may have an explicit limit.
    $maximum = if ($null -ne $saved.maxResidentMiB) { $saved.maxResidentMiB } else { $saved.residentMiB }
    Watch-TechConnectorQwenMemory -Worker $worker -InitialMiB $saved.residentMiB -MaximumMiB $maximum -ReserveMiB $saved.reserveMiB
    return
}
if ($Action -eq 'stop') {
    if ($worker) {
        Stop-Process -InputObject $worker
        $null = $worker.WaitForExit(10000)
        if (!$worker.HasExited) { throw 'Server is still running.' }
        Write-Output 'Stopped the local Qwen4 server.'
    } else { Write-Output 'No matching Qwen4 worker is running.' }
    return
}
if ($worker) {
    $info = Invoke-RestMethod -Uri 'http://127.0.0.1:8091/v1/models' -TimeoutSec 5 -MaximumRedirection 0
    if ($info.data.id -notcontains 'Qwen4-35B-A3B') { throw 'Unexpected model on port 8091.' }
    Write-Output "Ready at http://127.0.0.1:8091/v1 (PID $($worker.Id))."
    return
}
if ($Action -eq 'status') { Write-Output 'Stopped.'; return }
if ((Get-Item -LiteralPath $model).Length -ne 17214963808 -or (Get-Item -LiteralPath $part2).Length -ne 11520258240) {
    throw 'Both verified model pieces are required.'
}
if ([Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners().Port -contains 8091) {
    throw 'Port 8091 is already in use. No process was stopped.'
}
# The automatic profile is calibrated for this PC's 8 GiB GPU and 32 GiB RAM.
# Explicit offload settings and larger, unmeasured contexts retain the original profile.
. (Join-Path $PSScriptRoot 'Qwen4Profile.ps1')
$automatic = !$Classic -and !$PSBoundParameters.ContainsKey('CpuMoe') -and $Context -le 16384
$gpuLayers = 99
if ($automatic) {
    if (!$PSBoundParameters.ContainsKey('Context')) { $Context = 16384 }
    $gpuInfo = & "$env:SystemRoot\System32\nvidia-smi.exe" -i 0 --query-gpu=memory.free --format=csv,noheader,nounits
    if ($LASTEXITCODE -ne 0 -or "$gpuInfo" -notmatch '^\s*\d+\s*$') { throw 'Could not measure dedicated GPU memory.' }
    $freeGpu = [int]$gpuInfo
    $ram = [int](Get-Counter '\Memory\Available MBytes' -ErrorAction Stop).CounterSamples[0].CookedValue
    $editors = Get-Process -Name maya,blender,UnrealEditor,UnrealEditor-Cmd,houdini,Unity -ErrorAction SilentlyContinue
    $shared = $SharedDesktop -or $null -ne $editors
    $profileSettings = Get-TechConnectorQwenProfile -FreeGpuMiB $freeGpu -FreeRamMiB $ram -SharedDesktop:$shared -MaxResidentMiB $ResidentMiB -AllowSharedOffload:$AllowSharedOffload
    $gpuLayers = $profileSettings.GpuLayers
    $ResidentMiB = $profileSettings.ResidentMiB
    $cache = $profileSettings.ExpertCacheMiB
    $CpuMoe = $profileSettings.CpuMoe
    $batch = $profileSettings.Batch
    $processing = @('-b',"$batch",'-ub',"$batch",'--moe-cache-mib',"$cache",'--moe-cache-cpu-share','0.0','--ctx-checkpoints',"$ContextCheckpoints",'-t',"$($profileSettings.Threads)",'-tb',"$($profileSettings.BatchThreads)")
    if ($ContextCheckpoints) { $processing += @('--checkpoint-min-step','512') }
    Write-Output "Local planning profile $($profileSettings.Mode). Context $Context tokens. Input batch $batch. GPU expert cache $cache MiB. Initial resident limit $ResidentMiB MiB, maximum $($profileSettings.MaxResidentMiB) MiB."
} else {
    $processing = @('-b','256','-ub','128','-t','6','-tb','6')
}
$opts = @('-m',('"' + $model + '"'), '--host','127.0.0.1','--port','8091','--alias','Qwen4-35B-A3B',
          '-ngl',"$gpuLayers",'--n-cpu-moe',"$CpuMoe",'-c',"$Context",'-np','1','-fa','on','-ctk','q8_0','-ctv','q8_0',
          '--no-repack','--fit','off','--no-webui','--no-slots','--no-context-shift','--cors-origins','localhost','--no-cors-credentials','--cache-ram','0','--sleep-idle-seconds','120',
          '--jinja','--poll','0','--poll-batch','0','--prio','-1','--temp','1.0','--top-p','0.95','--top-k','20') + $processing
# Leave desktop headroom even if the worker reaches its working-set maximum.
$available = [int](Get-Counter '\Memory\Available MBytes' -ErrorAction Stop).CounterSamples[0].CookedValue
$reserve = if ($automatic) { $profileSettings.ReserveMiB } else { 2048 }
$minimum = $ResidentMiB + $reserve
if ($available -lt $minimum) {
    throw "Qwen4 needs $minimum MiB available for this setting including desktop headroom. Windows has $available MiB. Try again after more RAM is free."
}

Add-Type -Namespace TcLocal -Name Memory -MemberDefinition @"
[System.Runtime.InteropServices.DllImport("kernel32.dll", SetLastError=true)]
public static extern bool SetProcessWorkingSetSizeEx(IntPtr process, UInt64 min, UInt64 max, uint flags);
"@
$proc = Start-Process -FilePath $exe -WorkingDirectory $folder -ArgumentList $opts -WindowStyle Hidden -PassThru -RedirectStandardError $log -RedirectStandardOutput (Join-Path $PSScriptRoot 'server-output.log')
try {
    $proc.PriorityClass = [System.Diagnostics.ProcessPriorityClass]::BelowNormal
    if (![TcLocal.Memory]::SetProcessWorkingSetSizeEx($proc.Handle,[UInt64]65536,[UInt64]([uint64]$ResidentMiB * 1MB),4)) {
        throw "Could not set Qwen4 resident memory limit. Windows error $([Runtime.InteropServices.Marshal]::GetLastWin32Error())"
    }
    Set-TechConnectorQwenWorkerState -Path $state -State @{
       id=$proc.Id; start=$proc.StartTime.ToUniversalTime().Ticks.ToString(); automatic=$automatic
       residentMiB=$ResidentMiB; reserveMiB=$reserve; context=$Context; expertCacheMiB=$cache
       gpuLayers=$gpuLayers; contextCheckpoints=$ContextCheckpoints
       maxResidentMiB=if ($automatic) { $profileSettings.MaxResidentMiB } else { $ResidentMiB }
       batch=if ($automatic) { $batch } else { 256 }
       threads=if ($automatic) { $profileSettings.Threads } else { 6 }
       batchThreads=if ($automatic) { $profileSettings.BatchThreads } else { 6 }
    }
    if ($automatic) {
        $monitor = Start-Process -FilePath "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" -ArgumentList @(
            '-NoProfile','-NonInteractive','-File',('"' + $PSCommandPath + '"'),'watch','-WatchId',"$($proc.Id)"
        ) -WindowStyle Hidden -PassThru -RedirectStandardError (Join-Path $PSScriptRoot 'memory-monitor.err')
    }
    Write-Output "Loading Qwen4. PID $($proc.Id)."
    for ($i=0; $i -lt 180; $i++) {
        if ($proc.HasExited) {throw "Startup failed. See $log"}
        if ($automatic -and $monitor.HasExited) { throw 'The Qwen memory monitor exited during startup. Check memory-monitor.err.' }
        try {
            $info = Invoke-RestMethod -Uri 'http://127.0.0.1:8091/v1/models' -TimeoutSec 2 -MaximumRedirection 0
            if ($info.data.id -contains 'Qwen4-35B-A3B' -and !$proc.HasExited) {
                $health = Invoke-RestMethod -Uri 'http://127.0.0.1:8091/health' -TimeoutSec 2 -MaximumRedirection 0
                if ($health.status -eq 'ok') {
                    if ($automatic) {
                        $remaining = & "$env:SystemRoot\System32\nvidia-smi.exe" -i 0 --query-gpu=memory.free --format=csv,noheader,nounits
                        if ($LASTEXITCODE -ne 0 -or "$remaining" -notmatch '^\s*\d+\s*$' -or [int]$remaining -lt 1024) {
                            break
                        }
                    }
                    Write-Output 'Ready at http://127.0.0.1:8091/v1. Run Stop-Qwen4.cmd to release memory.'
                    return
                }
            }
        } catch {}
        Start-Sleep -Seconds 1
    }
    if ($null -ne $remaining) { throw "Could not confirm 1 GiB free GPU memory after loading. See $log" }
    throw "Server startup timed out. See $log"
} catch {
    if (!$proc.HasExited) { Stop-Process -InputObject $proc }
    throw
}
