# Maya scene visibility investigation — 2026-11-01

## Symptom and evidence

The user reports that Maya objects do not appear after loading the scene in the DCC viewer. No viewer window was opened during this investigation.

A read-only query of the currently connected Maya bridge returned 201 visible scene objects, including 13 meshes, with valid bounds for all 201. The existing full snapshot compiled headlessly to 201 viewer proxies, 46,434 render vertices, 86,542 triangles, and 48,815 frameable points. Eleven meshes had full geometry; two were bounds fallbacks because they exceeded the 50,000 vertex/face per-object limit. One had 63,760 vertices; the other had 195,418 vertices and 194,372 faces.

Raising the limit without changing transport failed: Maya truncated its captured output at exactly 8 MiB, leaving invalid JSON. The Maya scene snapshot now compresses large geometry before returning it over the authenticated bridge and decodes it in the desktop process. A targeted query of the 195,418 vertex mesh returned 194,372 faces in 5.6 seconds; a complete scene query with materials returned all 13 meshes as geometry in 6.75 seconds. The manual full refresh path now permits up to 250,000 vertices and faces per Maya mesh. Live animation sampling retains its smaller limits.

The viewer also uploaded the scene to the GPU before `frame_mesh_camera()` moved the CPU camera. Framing now synchronizes the GPU camera as well, preventing the GPU view from remaining pointed at an old, empty location after load.

## Verification and limit

The compact geometry decoder, generated Maya code, camera handoff, earlier refresh handoff, and scene proxy checks pass headlessly: 20 tests. Python parsing and targeted whitespace checks pass. This verifies source data and model availability and the new handoff behavior; it does not prove that the native viewer displays the scene. Graphical acceptance remains unverified until the user explicitly resumes viewer tests.
