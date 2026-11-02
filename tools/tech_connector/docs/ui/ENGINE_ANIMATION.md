# Engine animation, rigging and pose editing

[UI library](README.md) · [All asset editors](ENGINE_EDITORS.md) · [Conversion](CONVERSION.md) · [Keyboard shortcuts](HOTKEYS.md)

## Contents

- [Skeleton and pose updates](#skeleton-and-pose-updates)
- [Animation clips](#animation-clips)
- [Blend spaces](#blend-spaces)
- [Controllers and state trees](#controllers-and-state-trees)
- [Control rigs and retargeting](#control-rigs-and-retargeting)
- [In-game IK and motion matching](#in-game-ik-and-motion-matching)

Images below are real current Qt widgets, captured offscreen with sample assets and the application theme. They demonstrate controls, not live DCC transfer or native-player animation quality.

## Skeleton and pose updates

Open a Skeleton from Assets. **Structure** shows authored elements and the reference-joint view. **Hierarchy** edits bones, parents and reference transforms; **Sockets**, **Retarget Pose** and **Validation** address their named data. The joint view is a reference preview, not a deforming skinned-character comparison.

![Skeleton Hierarchy with reference-pose columns, joint viewport and Update Pose from Asset button](../assets/ui/11-skeleton-editor.png)

To update from animation or a pose preset:

1. Open **Hierarchy > Update Pose from Asset…**.
2. Select an Animation Clip or local-pose preset assigned to this Skeleton. A source assigned to another skeleton must be retargeted first.
3. For animation, enter a frame; fractional frames are allowed. Sampling uses the clip's sample rate. Pose presets do not use the frame input.
4. Choose **Reference pose** or **Retarget pose**. Choose translation, rotation and/or scale; scale is off initially.
5. Leave Bone selection empty for all matching bones, or enter comma-separated bone names. **Keep unmatched target bones unchanged** allows a partial source; disable it for strict matching.
6. Click **Preview changes** and inspect updated, unchanged and ignored source bones. Changing options invalidates the preview.
7. Click **Stage pose update**, inspect the skeleton, then **Save**. Use **Undo/Redo** before saving if needed.

![Actual pose-update dialog with source, frame, target, channel choices, preview results and Stage pose update](../assets/ui/12-reference-pose-options.png)

A reference-pose change does **not** rebind meshes or regenerate inverse bind matrices. Existing skin-binding data remains unchanged. Use an appropriate bind/rebind workflow and deformation checks before relying on it in a skinned character. Updating **Retarget pose** leaves reference bones untouched.

Local-pose presets currently use a `tc.data` asset with the `tech_connector.local_pose.v1` pose schema. The public `create_pose_asset` API creates them; there is no separate pose-preset creation button promised here. The sampler supports absolute local translation/scale vectors and local Euler-degree rotation channels. Bake or convert quaternion, mesh-space and additive source formats first. Unsupported sources, invalid frames, malformed keys and mismatched skeleton assignments fail explicitly.

## Animation clips

Open an Animation Clip to inspect **Timeline**, **Curves**, **Events**, **Root Motion** and **Compression**. Confirm duration, sample rate, loop policy, skeleton assignment and track data. Preview values and metadata are separate from a live native skeletal playback result. Root-motion settings must agree with the intended character movement. Imported events/curves need source-to-target validation.

## Blend spaces

Open a Blend Space. Its editor supports one or two dimensions. Set meaningful axis names/ranges and sample positions. Use the table to edit clip references, rate and mirror flags. Click or drag the yellow query cross, or enter exact input values; the displayed weights update together. Verify referenced clips exist and target the expected skeleton.

![Actual 2D Blend Space widget with authored samples, query cross, sample table and live weights](../assets/ui/13-blend-space.png)

1D sampling interpolates bracketing samples and clamps outside the authored range. 2D sampling uses deterministic triangulation and linear barycentric weights; outside the convex hull it projects to the nearest boundary edge. Collinear layouts remain usable. Duplicate positions share influence and repeated keys aggregate. These are editor/scripting evaluation features; native player skeletal blend integration is not established by this preview.

## Controllers and state trees

Animation Controllers expose **State Machine**, **Parameters**, **Transitions**, **Pose Graph** and **Debugger**. Define states and motion references, parameter types, transition conditions, blend durations and exit times. Use **Step**, **Play** and **Reset** in the debugger to inspect the active state and trace.

![Actual controller debugger showing a speed-driven transition and parameter values](../assets/ui/14-controller-debugger.png)

The debugger is a deterministic symbolic simulation. Its stick figure is an illustrative UI element, not the selected clip's sampled skeleton. It consumes triggers when a transition commits and can reach exit times beyond one cycle. It does not prove native interruption blending, layered pose mixing or a complete engine Animation Tree implementation. Inspect the real player for transitions, foot contacts and root motion.

## Control rigs and retargeting

Control Rig assets expose structure/graph/control/hierarchy/variable/debug/bake pages. IK Rig assets expose chain/goal and solver-related pages; IK Retargeter assets expose chain mapping, retarget poses, root motion, preview and bake pages. Some pages are property or guidance surfaces rather than a fully implemented live solver. Inspect validation and baked output. A hierarchy or transform preview does not establish that a recreated control rig drives the mesh correctly.

For imported characters, preserve skeleton, mesh and skin-binding links. A character conversion receipt remains **needs_review** until deformation, materials and source-specific behavior are checked. See [character conversion](CONVERSION.md#characters).

## In-game IK and motion matching

Procedural Animation Profile pages cover ground IK, limb setup, pelvis and runtime diagnostics. The public scripting runtime supports an explicit airborne IK bypass and zero-weight pose preservation; these clear cached plant anchors. Native measured-sole terrain IK follows a separate player implementation. Validate slopes, stairs, airborne transitions and contacts in the actual player.

Motion matching searches a baked library for pose/trajectory candidates. The host selector can account for elapsed time between searches. Library selection, native clip selection and final skeletal playback are distinct stages. There is no dedicated Motion Matching editor or complete native integration claimed by this guide. Start with the public/source API reference and inspect actual frame output when qualifying a workflow.
