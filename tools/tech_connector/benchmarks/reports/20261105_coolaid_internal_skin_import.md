# Coolaid internal skin import and live transfer — 2026-11-05

The production-body blocker was resolved using the existing official `maya_tools.Rigging.skinning_utils.import_skin_weights` function through the live Maya bridge. No desktop input or model inference was used. The original Maya file was not saved.

## Source selection and mapping

The current body_geo has 28,874 vertices. C:/temp/weights/body_geo_weights.xml has 29,094 and was not used. The existing body_geo1_Skinning_weights.xml has 28,874 with 245 saved influences. All influences resolved exactly or through 12 unique formatting-only aliases proposed by the importer's own resolver. The saved file's rest positions differ from the current mesh; equal vertex count is not a proof of identical topology/order or visual quality. The index importer was used on this matching-count body map; the resulting bind and deformation were then checked.

A staged copy under cp1103/iteration15/staged_body_weights maps the saved sources to existing rig names and uses the current mesh's expected filename. No scene joints were renamed; original weight files remain unchanged. The internal importer reported body_geo imported successfully in 19.08 seconds, no failure reports, and bind-pose preservation.

## Live proof

The unchanged official Maya export → Blender import prompt completed with the existing project functions. A fresh confirmation planned in 0.297 seconds and executed in 2.611 seconds. It wrote a 2,972,720-byte FBX and imported one production body mesh with a 269-bone skeleton and an armature modifier. All source joint names matched the first production import exactly.

An initial independent count check expected 268 because its selected-scope count omitted the origin ancestor; it remains recorded as failed. A live source-root query and name-by-name comparison confirmed 269 actual original joints, with no extra or missing names. A separate fresh pipeline confirmation used the corrected complete source skeleton and passed. Earlier blocked attempts remain separate evidence.

A reversible root translation moved a body vertex by 1 cm in Maya and 0.0100000066 m in Blender. Both poses restored to their original vertex positions. The imported mesh has 28,874 vertices, zero unweighted vertices, and 178 nonzero vertex groups; zero-weight influences are not retained as groups. Maximum imported per-vertex weight-sum deviation from one was approximately 0.001, so this is not an exact-normalization claim.

A clean Coolaid_weighted_body.blend contains one scene, one mesh and one 269-bone armature. A fresh hidden Blender process reopened it and independently verified vertex count, skin binding and zero unweighted vertices.

## Scope and artifacts

This qualifies the production body bind and skeleton/mesh transfer, not all outfits, facial deformation quality, animator-control reconstruction or retargeting. Other unskinned clothing/hair/accessory meshes were not bound with guessed maps. Maya's skin import is left active for inspection; the original scene file remains unsaved. Selection and reversible probe poses were restored. No application source code changed in this follow-up, so no new source regression suite or local/cloud timing comparison is claimed.

Raw reports, the original/staged weight mapping, saved Blender artifact, FBXs, and fresh-process readbacks are in cp1103/iteration15. Companion JSON preserves all successful and failed checks.
