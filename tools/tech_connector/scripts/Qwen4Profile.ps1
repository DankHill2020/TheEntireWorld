# Qwen4-35B-A3B UD-IQ3_XXS with the split llama.cpp build on Windows.
# Inputs are free memory, never total installed capacity.
function Set-TechConnectorQwenWorkerState {
    param([Parameter(Mandatory=$true)][string]$Path, [Parameter(Mandatory=$true)][hashtable]$State)
    # Status, the UI and the sampling process can read this while a worker
    # starts. Publish a complete document in one rename on the same volume.
    $pending = $Path + '.' + [Guid]::NewGuid().ToString('N') + '.tmp'
    $bytes = [Text.Encoding]::ASCII.GetBytes(($State | ConvertTo-Json))
    $stream = [IO.File]::Open($pending, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
    try {
        try { $stream.Write($bytes, 0, $bytes.Length) } finally { $stream.Dispose() }
        if ([IO.File]::Exists($Path)) {
            [IO.File]::Replace($pending, $Path, [NullString]::Value)
        } else {
            [IO.File]::Move($pending, $Path)
        }
    } finally {
        if ([IO.File]::Exists($pending)) { [IO.File]::Delete($pending) }
    }
}

function Get-TechConnectorQwenProfile {
    param(
        [Parameter(Mandatory=$true)][int]$FreeGpuMiB,
        [Parameter(Mandatory=$true)][int]$FreeRamMiB,
        [switch]$SharedDesktop,
        [switch]$AllowSharedOffload,
        [ValidateRange(4096,16000)][int]$MaxResidentMiB = 12032,
        [ValidateRange(1,1024)][int]$LogicalProcessors = [Environment]::ProcessorCount
    )
    $shared = $SharedDesktop -or $FreeRamMiB -lt 14080 -or $FreeGpuMiB -lt 5760
    $reserve = if ($shared) { 3072 } else { 2048 }
    # Keep extra room for the editor opening a file and for the planner itself.
    $margin = if ($shared) { [Math]::Min(512, [Math]::Max(0, $FreeRamMiB - $reserve - 4096)) } else { 0 }
    # Distinguish the safe startup limit from the lifetime cap. A worker
    # started beside an editor can reuse RAM released later by that editor.
    $maximum = [Math]::Min(12032, $MaxResidentMiB)
    $resident = [Math]::Min($maximum, [int]([Math]::Floor(($FreeRamMiB - $reserve - $margin) / 256.0) * 256))
    # Keep the full 16K slot. Reduce prefill scratch and GPU expert cache first.
    # On a shared GPU, keep the final expert layer on the CPU too. Reuse the
    # space for a cross-layer cache, with at least 1 GiB left for the editors.
    $cpuMoe = if ($shared) { 40 } else { 39 }
    $baseMiB = if ($shared) { 3328 } else { 3584 }
    $cache = if ($shared) {
        [Math]::Min(2048, [int]([Math]::Floor(($FreeGpuMiB - $baseMiB - 1024) / 256.0) * 256))
    } elseif ($FreeGpuMiB -ge 6784) { 2048 } else { 1024 }
    # On a shared desktop, batch prompt evaluation when there is room for
    # the larger scratch buffers and mapping cache. Never cut the KV window.
    $fastShared = $shared -and $resident -ge 10240 -and $cache -ge 1024 -and $LogicalProcessors -ge 8
    $batch = if (!$shared -or $fastShared) { 2048 } else { 512 }
    $threads = if (!$shared) { 7 } elseif ($fastShared) { 4 } else { 3 }
    $batchThreads = if (!$shared) { 8 } elseif ($fastShared) { 6 } else { 4 }
    $mode = if ($shared) { 'shared' } else { 'standard' }
    $gpuLayers = 99
    if ($AllowSharedOffload -and $FreeGpuMiB -ge 4608 -and $FreeGpuMiB -lt 4864 -and $resident -ge 4096) {
        # Keep attention on CUDA. Moving even one attention block onto
        # the CPU disables fused attention in this build. Reduce scratch
        # before splitting layers. 3328 + 256 + 1024 = 4608 MiB.
        $batch = 256
        $mode = 'shared-compact'
    } elseif ($AllowSharedOffload -and $FreeGpuMiB -lt 4608 -and $FreeGpuMiB -ge 4000 -and $resident -ge 4096) {
        # b13171, 16K, Q8 KV and 30 GPU layers: fit-params estimates
        # 1597 model + 451 context + 270 compute. Reserve another 402 MiB
        # for CUDA, plus the separate expert cache and 1 GiB for the desktop.
        $gpuLayers = 30
        $baseMiB = 2720
        $cache = [int]([Math]::Floor(($FreeGpuMiB - $baseMiB - 1024) / 256.0) * 256)
        $batch = 256
        $mode = 'shared-offload'
    } elseif ($resident -lt 4096 -or $FreeGpuMiB -lt 4864 -or $cache -lt 256) {
        throw "Insufficient free memory for local Qwen4. The shared profile needs at least 7168 MiB RAM and 4864 MiB VRAM. Keep the scene open and retry when memory is available."
    }
    [pscustomobject]@{
        Mode=$mode
        ResidentMiB=$resident
        MaxResidentMiB=$maximum
        ReserveMiB=$reserve
        ExpertCacheMiB=$cache
        CpuMoe=$cpuMoe
        GpuLayers=$gpuLayers
        BaseGpuMiB=$baseMiB
        Batch=$batch
        Threads=[Math]::Min($LogicalProcessors, $threads)
        BatchThreads=[Math]::Min($LogicalProcessors, $batchThreads)
    }
}

function Get-TechConnectorQwenLimit {
    param([int]$AvailableMiB, [int]$WorkingMiB, [int]$LimitMiB,
          [int]$MaximumMiB, [int]$ReserveMiB, [int]$StableSeconds)
    # Windows can reclaim memory-mapped weight pages while the KV slot stays intact.
    # Don't count another process's working set as reclaimable.
    $budget = $AvailableMiB + $WorkingMiB - $ReserveMiB
    if ($AvailableMiB -lt $ReserveMiB -or $budget -lt $LimitMiB) {
        $target = [int]([Math]::Floor(($budget - 256) / 256.0) * 256)
        return [Math]::Max(2048, [Math]::Min($LimitMiB, $target))
    }
    if ($StableSeconds -ge 15 -and $budget -ge ($LimitMiB + 768)) {
        # Recover faster after a large scene closes. Leave at least 512
        # MiB of slack beyond the reserve, even if the limit fills at once.
        $step = if ($budget -ge ($LimitMiB + 3072)) { 1024 } else { 256 }
        return [Math]::Min($MaximumMiB, $LimitMiB + $step)
    }
    return $LimitMiB
}

function Get-TechConnectorQwenSampleLimit {
    param([int]$AvailableMiB, [int]$WorkingMiB, [int]$LimitMiB,
          [int]$MaximumMiB, [int]$ReserveMiB, [long]$NowMs, [hashtable]$Window)
    # Require 15 seconds of continuous measured surplus. The old timer
    # counted quiet periods without spare memory and even suspended time.
    if ($AvailableMiB -lt 0 -or $WorkingMiB -lt 0) {
        $Window.Clear()
        return $LimitMiB
    }
    $candidate = Get-TechConnectorQwenLimit -AvailableMiB $AvailableMiB -WorkingMiB $WorkingMiB -LimitMiB $LimitMiB -MaximumMiB $MaximumMiB -ReserveMiB $ReserveMiB -StableSeconds 15
    if ($candidate -le $LimitMiB) {
        $Window.Clear()
        return $candidate
    }
    if (!$Window.Count -or $NowMs -lt $Window.last -or ($NowMs - $Window.last) -gt 2500) {
        $Window.start = $NowMs
        $Window.low = $candidate
    }
    $Window.last = $NowMs
    $Window.low = [Math]::Min($candidate, $Window.low)
    if (($NowMs - $Window.start) -lt 15000) { return $LimitMiB }
    $next = $Window.low
    $Window.Clear()
    return $next
}

function Watch-TechConnectorQwenMemory {
    param([System.Diagnostics.Process]$Worker,
          [ValidateRange(4096,12032)][int]$MaximumMiB, [int]$ReserveMiB,
          [ValidateRange(4096,12032)][int]$InitialMiB = $MaximumMiB)
    if ($InitialMiB -gt $MaximumMiB) { throw 'Initial Qwen4 limit exceeds configured maximum.' }
    Add-Type -Namespace TcLocal -Name Watch -MemberDefinition @"
[System.Runtime.InteropServices.DllImport("kernel32.dll", SetLastError=true)]
public static extern bool SetProcessWorkingSetSizeEx(IntPtr process, UIntPtr min, UIntPtr max, uint flags);
[System.Runtime.InteropServices.DllImport("kernel32.dll", SetLastError=true)]
private static extern bool GlobalMemoryStatusEx([System.Runtime.InteropServices.In,System.Runtime.InteropServices.Out] ulong[] data);
public static int FreeMiB() {
    ulong[] data = new ulong[8]; data[0] = 64;
    return GlobalMemoryStatusEx(data) ? (int)(data[2] >> 20) : -1;
}
"@
    $handle = $Worker.Handle
    $limit = $InitialMiB
    $window = @{}
    $clock = [Diagnostics.Stopwatch]::StartNew()
    while (!$Worker.HasExited) {
        $available = [TcLocal.Watch]::FreeMiB()
        $Worker.Refresh()
        if ($Worker.HasExited) { break }
        $next = Get-TechConnectorQwenSampleLimit -AvailableMiB $available -WorkingMiB ([int]($Worker.WorkingSet64/1MB)) -LimitMiB $limit -MaximumMiB $MaximumMiB -ReserveMiB $ReserveMiB -NowMs $clock.ElapsedMilliseconds -Window $window
        if ($next -ne $limit) {
            if ([TcLocal.Watch]::SetProcessWorkingSetSizeEx($handle,[UIntPtr]::new([UInt64]65536),[UIntPtr]::new([UInt64]$next * 1MB),4)) {
                $limit = $next
            } elseif (!$Worker.HasExited) {
                throw "Cannot adjust Qwen working set. Windows error $([Runtime.InteropServices.Marshal]::GetLastWin32Error())"
            }
        }
        [void]$Worker.WaitForExit(1000)
    }
}
