# Local agentic edit repeatability matrix

204 planned independent edit attempts: 12 task families × 17 prompt variants. Each attempt starts from a clean fixture and receives an independent post-preview behavior check. These are pure-Python coding fixtures, not live DCC tasks.

- Attempted: **36/204**
- Independently eligible: **11/36** (30.6% of attempted)
- Preview passed but independent behavior failed: **3**
- Effective serial throughput: **64.3 completed attempts/hour**, including failed-attempt time
- Median attempt time: **15.78s**

## By task family

| Family | Completed | Attempted | False previews |
| --- | ---: | ---: | ---: |
| blender_export_roots | 1 | 3 | 0 |
| blender_selection | 0 | 3 | 0 |
| connector_stage_order | 1 | 3 | 1 |
| maya_joint_namespace | 1 | 3 | 1 |
| maya_rig_naming | 3 | 3 | 0 |
| motionbuilder_plot_period | 3 | 3 | 0 |
| motionbuilder_take_interval | 1 | 3 | 0 |
| painter_enabled_channels | 0 | 3 | 0 |
| painter_texture_sets | 0 | 3 | 0 |
| tech_connector_stage_ref | 1 | 3 | 0 |
| unreal_asset_paths | 0 | 3 | 0 |
| unreal_import_destination | 0 | 3 | 1 |

## Agent loop versions

- `320d029e40757e96`: 11 attempts
- `b96d32390d6789ce`: 12 attempts
- `e21846579a7cd591`: 13 attempts

This matrix measures repeated local edit attempts on small fixtures. Prompt variants share their task family's semantics. A zero in this finite matrix would not establish zero general error rate or parity with any other coding agent.