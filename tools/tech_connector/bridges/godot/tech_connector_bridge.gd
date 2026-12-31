@tool
extends EditorPlugin

const FIRST_PORT := 7071
const PORT_COUNT := 20
const MAX_REQUEST_BYTES := 1048576
const SAVE_PROTOCOL := "scene.save_reviewed.v1"

var _server := TCPServer.new()
var _peers: Array[StreamPeerTCP] = []
var _buffers: Dictionary = {}
var _active_port := 0
var _save_session_id := ""


func _enter_tree() -> void:
	_save_session_id = Crypto.new().generate_random_bytes(16).hex_encode()
	for candidate in range(FIRST_PORT, FIRST_PORT + PORT_COUNT):
		if _server.listen(candidate, "127.0.0.1") == OK:
			_active_port = candidate
			_write_port_file(candidate)
			set_process(true)
			return
	push_error("Tech Connector could not open a Godot bridge port.")


func _exit_tree() -> void:
	set_process(false)
	for peer in _peers:
		peer.disconnect_from_host()
	_peers.clear()
	_buffers.clear()
	_server.stop()


func _process(_delta: float) -> void:
	if _server.is_connection_available():
		var peer := _server.take_connection()
		_peers.append(peer)
		_buffers[peer.get_instance_id()] = PackedByteArray()
	for peer in _peers.duplicate():
		peer.poll()
		var peer_id := peer.get_instance_id()
		if peer.get_status() != StreamPeerTCP.STATUS_CONNECTED:
			_drop_peer(peer)
			continue
		var available := peer.get_available_bytes()
		if available <= 0:
			continue
		var received := peer.get_data(available)
		if received[0] != OK:
			_drop_peer(peer)
			continue
		var buffer: PackedByteArray = _buffers.get(peer_id, PackedByteArray())
		buffer.append_array(received[1])
		if buffer.size() > MAX_REQUEST_BYTES:
			_send(peer, {"ok": false, "error": "Request exceeded the 1 MiB limit."})
			_drop_peer(peer)
			continue
		_buffers[peer_id] = buffer
		if buffer.has(10):
			_handle_request(peer, buffer.get_string_from_utf8().strip_edges())
			_drop_peer(peer)


func _handle_request(peer: StreamPeerTCP, raw: String) -> void:
	var request = JSON.parse_string(raw)
	if not request is Dictionary:
		_send(peer, {"ok": false, "error": "Invalid JSON request."})
		return
	if not _authorized(request):
		_send(peer, {"ok": false, "error": "A valid local Tech Connector bridge session is required.", "code": "bridge_authorization_required"})
		return
	var command := str(request.get("command", ""))
	var params: Dictionary = request.get("params", {}) if request.get("params", {}) is Dictionary else {}
	var response := _dispatch(command, params)
	_send(peer, response)


func _dispatch(command: String, params: Dictionary) -> Dictionary:
	match command:
		"session.info":
			var active_root := get_editor_interface().get_edited_scene_root()
			return _ok({
				"session_id": _save_session_id,
				"scene_save_protocol": SAVE_PROTOCOL,
				"scene_root_id": str(active_root.get_instance_id()) if active_root else "",
				"project": ProjectSettings.get_setting("application/config/name", ""),
				"project_path": ProjectSettings.globalize_path("res://"),
				"scene": active_root.scene_file_path if active_root else "",
				"process_id": OS.get_process_id(),
				"godot_version": Engine.get_version_info().get("string", ""),
				"active_port": _active_port,
			})
		"scene.snapshot", "scene.list_nodes":
			return _ok(_scene_snapshot(params))
		"scene.select_node":
			var node := _find_node(str(params.get("node_path", "")))
			if node == null:
				return _error("Godot node was not found.")
			get_editor_interface().get_selection().clear()
			get_editor_interface().get_selection().add_node(node)
			return _ok({"node_path": str(node.get_path()), "name": node.name})
		"scene.create_node":
			return _create_node(params)
		"scene.set_transform":
			return _set_transform(params)
		"scene.save":
			return _save_scene()
		SAVE_PROTOCOL:
			return _save_reviewed_scene(params)
		"scene.inspect_created_node":
			return _inspect_created_node(params)
		"scene.inspect_selection":
			return _inspect_selection(params)
		"scene.inspect_transform":
			return _inspect_transform(params)
		"workflow.inspect_scene_assembly":
			return _inspect_scene_assembly(params)
		_:
			return _error("Unknown Godot bridge command: %s" % command)


func _save_scene() -> Dictionary:
	var save_error := get_editor_interface().save_scene()
	if save_error != OK:
		return _error("Godot failed to save the active scene: %s" % save_error)
	var saved_root := get_editor_interface().get_edited_scene_root()
	var scene_path := saved_root.scene_file_path if saved_root else ""
	return _ok({
		"saved": true,
		"scene_path": scene_path,
		"absolute_path": ProjectSettings.globalize_path(scene_path) if not scene_path.is_empty() else "",
	})


# Recheck on the editor thread, immediately before the save. The controller's
# session.info request alone cannot protect against a switch to another tab.
func _save_reviewed_scene(params: Dictionary) -> Dictionary:
	if _save_session_id.is_empty() or params.get("session_id") != _save_session_id:
		return _error("The reviewed Godot session changed.")
	if params.get("process_id") != str(OS.get_process_id()) or params.get("port") != _active_port:
		return _error("The reviewed Godot process or port changed.")
	var root := get_editor_interface().get_edited_scene_root()
	if not root or params.get("scene_root_id") != str(root.get_instance_id()):
		return _error("The active scene instance changed after review.")
	var path := root.scene_file_path
	if not path.begins_with("res://") or params.get("scene_path") != path:
		return _error("The active scene path changed after review.")
	if params.get("project_path") != ProjectSettings.globalize_path("res://"):
		return _error("The active project changed after review.")
	if params.get("absolute_path") != ProjectSettings.globalize_path(path):
		return _error("The scene is outside the reviewed destination.")
	var digest := FileAccess.get_sha256(path)
	if digest.length() != 64 or params.get("sha256") != digest:
		return _error("The saved scene changed after review.")
	var response := _save_scene()
	if response.get("ok", false):
		if not is_instance_valid(root) or root != get_editor_interface().get_edited_scene_root() or root.scene_file_path != path:
			return _error("The editor changed scenes while saving. Inspect before retrying.")
		response["result"]["protocol"] = SAVE_PROTOCOL
	return response


func _scene_snapshot(params: Dictionary) -> Dictionary:
	var root := get_editor_interface().get_edited_scene_root()
	var rows: Array = []
	if root == null:
		return {"schema": "tech_connector.godot.scene_snapshot.v1", "scene": "", "nodes": rows}
	var selected_only := bool(params.get("selected_only", false))
	var selected := get_editor_interface().get_selection().get_selected_nodes()
	var queue: Array[Node] = [root]
	var limit := maxi(1, int(params.get("limit", 500)))
	while not queue.is_empty() and rows.size() < limit:
		var node: Node = queue.pop_front()
		if not selected_only or node in selected:
			var row := {"name": node.name, "path": str(node.get_path()), "type": node.get_class(), "child_count": node.get_child_count()}
			if node is Node3D:
				row["position"] = [node.position.x, node.position.y, node.position.z]
				row["rotation_degrees"] = [node.rotation_degrees.x, node.rotation_degrees.y, node.rotation_degrees.z]
				row["scale"] = [node.scale.x, node.scale.y, node.scale.z]
			rows.append(row)
		for child in node.get_children():
			queue.append(child)
	return {"schema": "tech_connector.godot.scene_snapshot.v1", "scene": root.scene_file_path, "nodes": rows, "truncated": not queue.is_empty()}


func _create_node(params: Dictionary) -> Dictionary:
	var root := get_editor_interface().get_edited_scene_root()
	if root == null:
		return _error("Open or create a Godot scene before adding a node.")
	var parent: Node = _find_node(str(params.get("parent_path", "")))
	if parent == null:
		return _error("The requested parent was not found.")
	var child_name := str(params.get("name", ""))
	if child_name.is_empty() or child_name.contains("/") or parent.has_node(NodePath(child_name)):
		return _error("Choose a valid, unused child name.")
	var type_name := str(params.get("type", "Node3D"))
	if not ClassDB.can_instantiate(type_name) or not ClassDB.is_parent_class(type_name, "Node"):
		return _error("Unsupported Godot node type: %s" % type_name)
	var node = ClassDB.instantiate(type_name)
	node.name = str(params.get("name", type_name))
	parent.add_child(node)
	node.owner = root
	return _ok({"node_path": str(node.get_path()), "name": node.name, "type": node.get_class()})


func _set_transform(params: Dictionary) -> Dictionary:
	var node := _find_node(str(params.get("node_path", "")))
	if not node is Node3D:
		return _error("The target is not a Node3D.")
	if params.get("position") is Array and params.position.size() == 3:
		node.position = Vector3(float(params.position[0]), float(params.position[1]), float(params.position[2]))
	if params.get("rotation_degrees") is Array and params.rotation_degrees.size() == 3:
		node.rotation_degrees = Vector3(float(params.rotation_degrees[0]), float(params.rotation_degrees[1]), float(params.rotation_degrees[2]))
	if params.get("scale") is Array and params.scale.size() == 3:
		node.scale = Vector3(float(params.scale[0]), float(params.scale[1]), float(params.scale[2]))
	return _ok({"node_path": str(node.get_path()), "position": [node.position.x, node.position.y, node.position.z]})


func _inspect_created_node(params: Dictionary) -> Dictionary:
	var root := get_editor_interface().get_edited_scene_root()
	var parent := _find_node(str(params.get("parent_path", "")))
	var child_name := str(params.get("name", ""))
	if root == null or parent == null or child_name.is_empty() or child_name.contains("/"):
		return _error("An explicit child and its reviewed scene parent are required.")
	var child := parent.get_node_or_null(NodePath(child_name))
	if child == null or child.get_parent() != parent or child.owner != root:
		return _error("The requested child is missing or belongs to another scene.")
	return _ok({"name": str(child.name), "type": child.get_class(), "path": str(child.get_path())})


func _inspect_selection(params: Dictionary) -> Dictionary:
	var target := _find_node(str(params.get("node_path", "")))
	var selected := get_editor_interface().get_selection().get_selected_nodes()
	return _ok({"selected_alone": target != null and selected.size() == 1 and selected[0] == target})


func _inspect_transform(params: Dictionary) -> Dictionary:
	var target := _find_node(str(params.get("node_path", "")))
	if not target is Node3D:
		return _error("No matching Node3D in the active scene.")
	return _ok({
		"position": [target.position.x, target.position.y, target.position.z],
		"rotation_degrees": [target.rotation_degrees.x, target.rotation_degrees.y, target.rotation_degrees.z],
		"scale": [target.scale.x, target.scale.y, target.scale.z],
	})


func _inspect_scene_assembly(params: Dictionary) -> Dictionary:
	var root := get_editor_interface().get_edited_scene_root()
	var node := _find_node(str(params.get("node_path", "TC_WorkflowNode")))
	var scene_path := root.scene_file_path if root else ""
	var expected_type := str(params.get("expected_type", "Node3D"))
	var expected_position = params.get("expected_position", [1.0, 2.0, 3.0])
	var position_matches := false
	if node is Node3D and expected_position is Array and expected_position.size() == 3:
		position_matches = node.position.is_equal_approx(Vector3(
			float(expected_position[0]),
			float(expected_position[1]),
			float(expected_position[2])
		))
	var scene_saved := not scene_path.is_empty() and FileAccess.file_exists(scene_path)
	return _ok({
		"scene_path": scene_path,
		"absolute_path": ProjectSettings.globalize_path(scene_path) if scene_saved else "",
		"node_path": str(node.get_path()) if node else "",
		"node_type": node.get_class() if node else "",
		"parity_checks": {
			"scene tree": root != null and node != null,
			"node type": node != null and node.get_class() == expected_type,
			"node transform": position_matches,
			"saved scene state": scene_saved,
		},
	})


func _find_node(path: String) -> Node:
	var root := get_editor_interface().get_edited_scene_root()
	if root == null:
		return null
	if path.is_empty() or path == "." or path == str(root.get_path()):
		return root
	return root.get_node_or_null(NodePath(path))


func _authorized(request: Dictionary) -> bool:
	var session_path := OS.get_environment("TECH_CONNECTOR_BRIDGE_SESSION_FILE")
	if session_path.is_empty():
		var local_app_data := OS.get_environment("LOCALAPPDATA")
		if local_app_data.is_empty():
			return false
		session_path = local_app_data.path_join("TechConnector").path_join("licensing").path_join("bridge_session.json")
	if not FileAccess.file_exists(session_path):
		return false
	var file := FileAccess.open(session_path, FileAccess.READ)
	var session = JSON.parse_string(file.get_as_text())
	if not session is Dictionary:
		return false
	var hosts = session.get("hosts", [])
	var expected := str(session.get("session_token", ""))
	var supplied := str(request.get("bridge_session", ""))
	var issued_text := str(session.get("issued_at", "")).trim_suffix("Z")
	var expires_text := str(session.get("expires_at", "")).trim_suffix("Z")
	var issued := Time.get_unix_time_from_datetime_string(issued_text)
	var expires := Time.get_unix_time_from_datetime_string(expires_text)
	var now := Time.get_unix_time_from_system()
	return (
		hosts is Array
		and "godot" in hosts
		and expected.length() >= 32
		and supplied == expected
		and issued > 0
		and issued < expires
		and issued <= now
		and now < expires
	)


func _write_port_file(port: int) -> void:
	var local_app_data := OS.get_environment("LOCALAPPDATA")
	if local_app_data.is_empty():
		return
	for folder in ["TechConnector", "TA_AI_Studio_MCPHost"]:
		var directory := local_app_data.path_join(folder)
		DirAccess.make_dir_recursive_absolute(directory)
		var file := FileAccess.open(directory.path_join("godot_port.txt"), FileAccess.WRITE)
		if file:
			file.store_string(str(port))


func _send(peer: StreamPeerTCP, payload: Dictionary) -> void:
	peer.put_data((JSON.stringify(payload) + "\n").to_utf8_buffer())


func _drop_peer(peer: StreamPeerTCP) -> void:
	_buffers.erase(peer.get_instance_id())
	_peers.erase(peer)
	peer.disconnect_from_host()


func _ok(result) -> Dictionary:
	return {"ok": true, "result": result}


func _error(message: String) -> Dictionary:
	return {"ok": false, "error": message}
