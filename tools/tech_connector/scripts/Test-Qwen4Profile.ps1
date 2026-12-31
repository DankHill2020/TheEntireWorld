$ErrorActionPreference='Stop'
. "$PSScriptRoot/Qwen4Profile.ps1"
$stateFile = Join-Path ([IO.Path]::GetTempPath()) ('tc-worker-' + [Guid]::NewGuid().ToString('N') + '.json')
try {
    foreach ($sequence in 1,2,3) {
        Set-TechConnectorQwenWorkerState -Path $stateFile -State @{ id=$sequence; start="time-$sequence" }
        $state = Get-Content -LiteralPath $stateFile -Raw | ConvertFrom-Json
        if ($state.id -ne $sequence -or $state.start -ne "time-$sequence") {throw 'Incomplete worker file'}
    }
} finally {
    if (Test-Path -LiteralPath $stateFile) { Remove-Item -LiteralPath $stateFile }
}
$count=0
foreach($gpu in 0,4863,4864,4941,5120,5759,5760,6783,6784,8192) {
    foreach ($ram in 0,7167,7168,7294,8192,13490,14079,14080,16800) {
        foreach($force in $true,$false) {
            $count++
            try { $p=Get-TechConnectorQwenProfile -FreeGpuMiB $gpu -FreeRamMiB $ram -SharedDesktop:$force -LogicalProcessors 16 }
            catch { if (($gpu -lt 4864 -or $ram -lt 7168) -and $_.Exception.Message.StartsWith('Insufficient free memory')) {continue};throw }
            if ($gpu -lt 4864 -or $ram -lt 7168 -or $p.ResidentMiB+$p.ReserveMiB -gt $ram -or
                $p.ExpertCacheMiB+$p.BaseGpuMiB+1024 -gt $gpu -or $p.ResidentMiB -gt 12032) { throw 'Unsafe profile' }
            if ($force -or $ram -lt 14080 -or $gpu -lt 5760) {
                if ($p.CpuMoe -ne 40 -or $p.ReserveMiB -lt 3072) {throw 'Shared profile missing'}
                if ($gpu -ge 5376 -and $ram -ge 13824) {
                    if ($p.Batch -ne 2048 -or $p.Threads -ne 4 -or $p.BatchThreads -ne 6) {throw 'Shared batch too small'}
                } elseif ($p.Batch -ne 512 -or $p.Threads -ne 3 -or $p.BatchThreads -ne 4) {throw 'Missing low-memory fallback'}
            } elseif ($p.Batch -ne 2048 -or $p.ResidentMiB -ne 12032) { throw 'Standard profile changed' }
        }
    }
}
foreach ($gpu in 3999,4000,4096,4256,4512,4607,4608,4863,4864,6399,6400,8192) {
    try { $split=Get-TechConnectorQwenProfile -AllowSharedOffload -FreeGpuMiB $gpu -FreeRamMiB 9216 }
    catch { if ($gpu -lt 4000 -and $_.Exception.Message.StartsWith("Insufficient free memory")) {continue}; throw }
    if ($gpu -lt 4000 -or $split.BaseGpuMiB + $split.ExpertCacheMiB + 1024 -gt $gpu) { throw 'Unsafe offload' }
    if ($gpu -ge 6400 -and $split.ExpertCacheMiB -ne 2048) { throw 'Unused GPU cache headroom' }
    if ($gpu -ge 4608 -and $gpu -lt 4864 -and ($split.Mode -ne 'shared-compact' -or $split.Batch -ne 256 -or $split.ExpertCacheMiB -ne 256)) { throw 'Expected compact CUDA profile' }
    if ($gpu -lt 4608) {
        if ($split.GpuLayers -ne 30 -or $split.CpuMoe -ne 40 -or $split.Batch -ne 256 -or
            $split.ReserveMiB -lt 3072) { throw 'Shared offload configuration changed' }
    } elseif ($split.GpuLayers -ne 99) { throw 'Unexpected offload on roomy GPU' }
}
$boundary=0
foreach($gpu in 5375,5376) {
    foreach($ram in 13823,13824) {
        foreach($cpus in 2,7,8) {
            foreach($cap in 9984,10240) {
                $p=Get-TechConnectorQwenProfile -FreeGpuMiB $gpu -FreeRamMiB $ram -SharedDesktop -MaxResidentMiB $cap -LogicalProcessors $cpus
                $fast=$gpu -eq 5376 -and $ram -eq 13824 -and $cpus -eq 8 -and $cap -eq 10240
                if (($p.Batch -eq 2048) -ne $fast -or $p.ResidentMiB -gt $cap -or $p.Threads -gt $cpus -or $p.BatchThreads -gt $cpus) { throw 'Incorrect batch crossover' }
                $boundary++
            }
        }
    }
}
# Exercise the real PowerShell parameter binding. Previously the profile's
# 4096-9984 MiB outputs passed these calculations but failed on assignment.
$launcher = Join-Path $PSScriptRoot 'Qwen4.ps1'
foreach ($limit in 4096,6912,8192,9984,12032) {
    $null = & $launcher -Action status -ResidentMiB $limit
}
$limit = Get-TechConnectorQwenLimit -AvailableMiB 900 -WorkingMiB 11900 -LimitMiB 12032 -MaximumMiB 12032 -ReserveMiB 3072 -StableSeconds 0
if ($limit -gt 9728 -or $limit -lt 9000) { throw "Did not release working set under pressure: $limit" }
$held = Get-TechConnectorQwenLimit -AvailableMiB 5600 -WorkingMiB $limit -LimitMiB $limit -MaximumMiB 12032 -ReserveMiB 3072 -StableSeconds 3
if ($held -ne $limit) { throw 'Expanded too soon' }
$restored = Get-TechConnectorQwenLimit -AvailableMiB 5600 -WorkingMiB $limit -LimitMiB $limit -MaximumMiB 12032 -ReserveMiB 3072 -StableSeconds 16
if ($restored -ne ($limit + 256)) { throw 'Did not recover gradually' }
foreach ($free in 0,500,1800,2800,4096,12288) {
    foreach ($used in 128,4096,8192) {
        $next = Get-TechConnectorQwenLimit -AvailableMiB $free -WorkingMiB $used -LimitMiB 8192 -MaximumMiB 8192 -ReserveMiB 3072 -StableSeconds 45
        if ($next -lt 2048 -or $next -gt 8192) {throw 'Working set outside guardrails'}
    }
}
# Simulate a long-lived worker. Keep the full slot, startup GPU settings
# and desktop reserve while previously unavailable RAM comes back.
$workerProfile = Get-TechConnectorQwenProfile -FreeGpuMiB 4864 -FreeRamMiB 8448 -SharedDesktop
if ($workerProfile.ResidentMiB -ne 4864 -or $workerProfile.MaxResidentMiB -ne 12032 -or
    $workerProfile.ExpertCacheMiB -ne 512 -or $workerProfile.ReserveMiB -ne 3072) { throw 'Missing separate worker cap' }
$sample = @{LimitMiB=$workerProfile.ResidentMiB; MaximumMiB=$workerProfile.MaxResidentMiB; ReserveMiB=$workerProfile.ReserveMiB; Window=@{}}
foreach ($second in 0..15) {
    $next = Get-TechConnectorQwenSampleLimit @sample -AvailableMiB 18000 -WorkingMiB 3500 -NowMs ($second*1000)
    if ($second -lt 15 -and $next -ne 4864) { throw 'Expanded without sustained headroom' }
}
if ($next -ne 5888) { throw 'Remained stuck at the startup limit' }
$sample.LimitMiB=$next
$next = Get-TechConnectorQwenSampleLimit @sample -AvailableMiB 2100 -WorkingMiB 5700 -NowMs 16000
if ($next -gt 4728 -or $next -lt 2048) { throw 'Memory pressure did not immediately reclaim the reserve' }

# A transient large surplus, a missing counter, or a pause cannot trick
# the monitor into raising the working set on the next healthy sample.
foreach ($interruption in 3072,-1,-2) {
    $sample.Window.Clear()
    $sample.LimitMiB=4864
    foreach ($second in 0..30) {
        if ($interruption -eq -2 -and $second -in 14,15) { continue }
        $available = if ($second -eq 15) { $interruption } else { 18000 }
        $next = Get-TechConnectorQwenSampleLimit @sample -AvailableMiB $available -WorkingMiB 4864 -NowMs ($second*1000)
        if ($next -ne 4864) { throw "Grew across an interruption at $second" }
    }
    $next = Get-TechConnectorQwenSampleLimit @sample -AvailableMiB 4000 -WorkingMiB 4864 -NowMs 31000
    if ($next -ne 5120) { throw 'Did not honor smallest sustained surplus' }
}

foreach ($cap in 4864,5120,6912,12032,16000) {
    $p = Get-TechConnectorQwenProfile -FreeGpuMiB 4864 -FreeRamMiB 8448 -MaxResidentMiB $cap
    $sample.Window.Clear()
    $sample.MaximumMiB=$p.MaxResidentMiB
    $sample.LimitMiB=$p.ResidentMiB
    foreach ($second in 0..132) {
        $sample.LimitMiB = Get-TechConnectorQwenSampleLimit @sample -AvailableMiB 18000 -WorkingMiB 3500 -NowMs ($second*1000)
        if ($sample.LimitMiB -gt $cap -or $sample.LimitMiB -gt 12032) { throw 'Exceeded explicit or safe cap' }
    }
    if ($sample.LimitMiB -ne [Math]::Min(12032,$cap)) { throw 'Failed to converge after sustained release' }
}
Write-Output "3 worker publications, $count startup profiles, $boundary batch boundaries, 5 launcher bindings, 21 adjustment checks and adaptive memory simulations passed."
