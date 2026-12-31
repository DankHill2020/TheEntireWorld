# Qwen4 shared desktop launcher

This launcher targets the Windows split Qwen4-35B-A3B UD-IQ3_XXS installation with the local llama-b13171 build. Keep `Qwen4.ps1` and `Qwen4Profile.ps1` together beside the two GGUF parts and the runtime directory. The scripts do not download models, change the selected provider, or call a cloud API.

## Startup and memory

Run the installed script with `start` or `status`. The launcher recognizes its own process using the path, process ID and start time. A healthy running worker retains its configuration. Updated settings take effect on the next start.

For automatic starts, the launcher reads available RAM, dedicated GPU memory and the running editor names. It selects the shared profile for Maya, Unreal Editor, Blender, Houdini and Unity or when headroom is low. `-SharedDesktop` requests this profile explicitly. On the target 8 GiB card the profile budgets at least 1 GiB of graphics headroom at launch. GPU allocations are set when the model loads. A scene opened later can still use that headroom. The monitor adjusts the CPU working set independently and gradually restores it when memory is available.

The shared profile targets 3 GiB of free RAM, uses a 16,384-token context by default, and needs at least 7,168 MiB of available RAM and 4,864 MiB of available graphics memory to start. The settings reflect measurements on this particular installation. Larger input batches require at least eight logical cores, a working set budget of 10,240 MiB and a GPU expert cache of 1,024 MiB. Smaller batches keep the context window intact. Overrides such as `-CpuMoe`, `-Classic` or a 32,768-token context use the manual path. Free disk cleanup goals are advisory.

With at least 6,400 MiB of free graphics memory, the shared profile can allocate a 2,048 MiB GPU expert cache. The default startup minimum stays at 4,864 MiB. With `-AllowSharedOffload`, 4,608–4,863 MiB uses a smaller input batch and keeps attention on CUDA. From 4,000 to 4,607 MiB it can offload some layers to the CPU. All automatic profiles check that at least 1 GiB of dedicated graphics memory is still available after loading. The CPU memory budget can recover while the worker is running. GPU placement changes on a new worker start.

## Comparing the local 7B worker

On Windows with one 8 GiB RTX 3060 Ti, Tech Connector can select GPU layers for the measured Qwen2.5-Coder 7B Q4_K_M digest at up to 16,384 tokens. It checks local Ollama's inventory and current residency, budgets a 1 GiB desktop reserve and allows for the larger F16 KV cache. A cold load requests all 29 layers at 6,592 MiB free or more. Tighter memory budgets can make generation much slower. Explicit request options and `ollama_num_gpu` have priority. Set `ollama_adaptive_placement` to false to leave the decision to Ollama. A warmup should specify the same `num_ctx` as generation if it needs a predictable placement.

Other models, unrecognized hardware, remote servers and unavailable measurements retain the runtime's own placement policy. The requested layer count in the inference metrics records the request. Check the runner log and `/api/ps` for the placement that actually loaded.

## Diagnostics and verification

- Check `worker.json` for the startup budget, actual batch size, cache and thread counts. Check `server.log` for prefill and generation speed and `memory-monitor.err` for monitor errors.
- Run `powershell.exe -NoProfile -File tech_connector/scripts/Test-Qwen4Profile.ps1` from the tools checkout to exercise the profile boundaries and worker status publication. These checks do not load the model.
- Compare matched requests using the [local development qualification procedure](../../tests/dev100/README.md). Record available RAM and VRAM, active editors and cold versus warm state. Keep first attempts, retries, review time, independent verification and host execution separate. A fast rejected response is a failed request.

