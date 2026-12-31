"""Shared UI helpers that leave the Qt binding choice to the host."""


def _browse_animation_file(parent, clip_key, line_edit, file_dialog):
    """Fill the animation field only when the user chooses a file."""
    file_path, _ = file_dialog.getOpenFileName(
        parent,
        f"Select {clip_key.replace('_', ' ').title()} Animation",
        "",
        "Animation Files (*.fbx *.glb *.gltf *.uasset *.anim);;All Files (*.*)",
    )
    if file_path:
        line_edit.setText(file_path)
