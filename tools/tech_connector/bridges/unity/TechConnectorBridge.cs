#if UNITY_EDITOR
using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.IO;
using System.Globalization;
using System.Net;
using System.Net.Sockets;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace TechConnector
{
    [InitializeOnLoad]
    public static class TechConnectorBridge
    {
        private const int FirstPort = 7041;
        private const int PortCount = 20;
        private const int MaxRequestCharacters = 64 * 1024 * 1024;
        private const int MaxInFlightRequests = 8;
        private static readonly ConcurrentQueue<WorkItem> Pending = new ConcurrentQueue<WorkItem>();
        private static readonly SemaphoreSlim InFlight = new SemaphoreSlim(MaxInFlightRequests, MaxInFlightRequests);
        private static TcpListener listener;
        private static Thread listenerThread;
        private static int activePort;
        private static string bridgeSessionPath;
        public delegate bool GraphPatchHandler(GameObject target, string graphJson, out string error);
        private static readonly Dictionary<string, GraphPatchHandler> GraphPatchHandlers = new Dictionary<string, GraphPatchHandler>(StringComparer.OrdinalIgnoreCase);

        public static void RegisterGraphPatchHandler(string domain, GraphPatchHandler handler)
        {
            if (string.IsNullOrWhiteSpace(domain) || handler == null)
                throw new ArgumentException("A graph patch domain and handler are required.");
            GraphPatchHandlers[domain] = handler;
        }

        [Serializable]
        private sealed class Request
        {
            public string command;
            public string code;
            public string bridge_session;
            public string filepath;
            public string destination_folder;
            public string gameobject_name;
            public string destination_path;
            public string material_name;
            public string material_path;
            public string shader_name;
            public string model_path;
            public string prefab_path;
            public string instance_name;
            public float[] position;
            public float[] rotation;
            public float[] scale;
            public int expected_process_id;
            public int expected_scene_handle;
            public bool instantiate;
            public bool selected_only;
            public bool include_geometry = true;
            public bool include_materials = true;
            public int limit = 500;
            public string source_path;
            public long expected_source_size;
            public string transaction_id;
            public RoundTripOperation[] operations;
            public string source_native_id;
            public string feature;
            public string native_payload_json;
        }

        [Serializable]
        private sealed class RoundTripOperation
        {
            public string source_native_id;
            public RoundTripChanges changes;
        }

        [Serializable]
        private sealed class RoundTripChanges
        {
            public bool has_translation;
            public float[] translation;
            public bool has_world_matrix;
            public float[] world_matrix;
            public bool has_visible;
            public bool visible;
            public bool has_topology_positions;
            public float[] topology_positions;
            public RoundTripAnimationCurve[] animation_curves;
            public RoundTripNamedValue[] material_parameters;
            public RoundTripNamedValue[] rig_attributes;
            public string material_graph_json;
            public string rig_graph_json;
            public bool has_topology_mesh;
            public RoundTripTopologyMesh topology_mesh;
        }

        [Serializable]
        private sealed class RoundTripAnimationCurve
        {
            public string clip_path;
            public string relative_path;
            public string component_type;
            public string attribute;
            public string layer;
            public string pre_wrap_mode;
            public string post_wrap_mode;
            public RoundTripKeyframe[] keys;
        }

        [Serializable]
        private sealed class RoundTripKeyframe
        {
            public float frame;
            public float value;
            public float in_tangent;
            public float out_tangent;
            public float in_weight;
            public float out_weight;
        }

        [Serializable]
        private sealed class RoundTripNamedValue
        {
            public string name;
            public string kind;
            public float[] numbers;
            public string text;
            public bool boolean;
        }

        [Serializable]
        private sealed class RoundTripTopologyMesh
        {
            public float[] positions;
            public int[] indices;
            public int[] face_sizes;
            public float[] normals;
            public float[] uvs;
            public int[] submesh_face_counts;
            public string expected_topology_sha256;
        }

        [Serializable]
        private sealed class Response
        {
            public bool ok;
            public string result;
            public string error;
            public string code;
        }

        [Serializable]
        private sealed class BridgeSessionFile
        {
            public string schema;
            public string session_token;
            public string issued_at;
            public string expires_at;
            public string[] hosts;
        }

        [Serializable]
        private sealed class SessionInfo
        {
            public string project;
            public string project_path;
            public string scene;
            public int scene_handle;
            public int process_id;
            public string unity_version;
            public int active_port;
        }

        [Serializable]
        private sealed class SceneObjectInfo
        {
            public string id;
            public string native_id;
            public string name;
            public string parent_id;
            public string type;
            public string[] shape_types;
            public float[] bbox;
            public float[] position;
            public float[] translation;
            public float[] rotation;
            public string rotation_order;
            public float[] rotation_quaternion;
            public float[] scale;
            public float[] world_matrix;
            public bool active;
            public bool visible;
            public string source_asset_path;
            public string source_asset_absolute_path;
            public GeometryInfo geometry;
            public List<MaterialInfo> materials = new List<MaterialInfo>();
            public List<MaterialAssignmentInfo> material_assignments = new List<MaterialAssignmentInfo>();
            public List<ComponentInfo> components = new List<ComponentInfo>();
        }

        [Serializable]
        private sealed class ComponentInfo
        {
            public string type;
            public string native_id;
        }

        [Serializable]
        private sealed class GeometryInfo
        {
            public string representation = "mesh";
            public string coordinate_space = "object";
            public float[] vertices_f32;
            public int[] indices;
            public float[] normals_f32;
            public float[] uvs_f32;
            public string active_uv_set = "uv0";
        }

        [Serializable]
        private sealed class MaterialInfo
        {
            public string name;
            public string source_material_id;
            public string source_shader;
            public float[] color;
            public float roughness;
            public float metalness;
            public float specular;
            public float opacity;
            public float[] emission_color;
            public List<TextureBindingInfo> textures = new List<TextureBindingInfo>();
        }

        [Serializable]
        private sealed class TextureBindingInfo
        {
            public string channel;
            public string path;
            public string color_space;
            public string uv_set = "uv0";
            public string source_channel;
        }

        [Serializable]
        private sealed class MaterialAssignmentInfo
        {
            public string material_id;
            public int slot_index;
            public int[] face_indices = new int[0];
            public string uv_set = "uv0";
        }

        [Serializable]
        private sealed class SnapshotIsolation
        {
            public bool selected_only;
            public bool include_geometry;
            public bool include_materials;
        }

        [Serializable]
        private sealed class SceneSnapshot
        {
            public string schema = "tech_connector.unity.scene_snapshot.v1";
            public string provider_id = "unity";
            public string scene;
            public bool scene_modified;
            public string application_version;
            public string unit_linear = "meters";
            public string up_axis = "y";
            public float current_time;
            public float fps;
            public string[] selection;
            public SnapshotIsolation isolation;
            public List<SceneObjectInfo> objects = new List<SceneObjectInfo>();
        }

        private sealed class WorkItem
        {
            public string Json;
            public readonly ManualResetEventSlim Completed = new ManualResetEventSlim(false);
            public string ResponseJson;
            public int State;
        }

        static TechConnectorBridge()
        {
            EditorApplication.update += ProcessPending;
            AssemblyReloadEvents.beforeAssemblyReload += Stop;
            EditorApplication.quitting += Stop;
            Start();
        }

        [MenuItem("Tools/Tech Connector/Restart Bridge")]
        public static void Restart()
        {
            Stop();
            Start();
        }

        private static void Start()
        {
            if (listener != null)
                return;
            bridgeSessionPath = ResolveBridgeSessionPath();
            for (int port = FirstPort; port < FirstPort + PortCount; port++)
            {
                try
                {
                    listener = new TcpListener(IPAddress.Loopback, port);
                    listener.Start();
                    activePort = port;
                    WritePortFile(port);
                    listenerThread = new Thread(ListenLoop) { IsBackground = true, Name = "TechConnectorUnityBridge" };
                    listenerThread.Start();
                    Debug.Log("Tech Connector Unity bridge listening on 127.0.0.1:" + port);
                    return;
                }
                catch (SocketException)
                {
                    if (listener != null)
                        listener.Stop();
                    listener = null;
                }
            }
            Debug.LogError("Tech Connector could not find an available Unity bridge port.");
        }

        private static void Stop()
        {
            TcpListener current = listener;
            listener = null;
            activePort = 0;
            if (current != null)
                current.Stop();
        }

        private static void ListenLoop()
        {
            while (listener != null)
            {
                try
                {
                    TcpClient client = listener.AcceptTcpClient();
                    if (!InFlight.Wait(0))
                    {
                        WriteImmediateResponse(client, Error("Unity bridge is busy; retry after the active Editor operations finish."));
                        continue;
                    }
                    ThreadPool.QueueUserWorkItem(_ => HandleClient(client));
                }
                catch (Exception exception)
                {
                    if (listener != null)
                        Debug.LogWarning("Tech Connector bridge request failed: " + exception.Message);
                }
            }
        }

        private static void HandleClient(TcpClient client)
        {
            try
            {
                client.ReceiveTimeout = 15000;
                client.SendTimeout = 15000;
                using (client)
                using (NetworkStream stream = client.GetStream())
                using (StreamReader reader = new StreamReader(stream, Encoding.UTF8, false, 4096, true))
                using (StreamWriter writer = new StreamWriter(stream, new UTF8Encoding(false), 4096, true))
                {
                    string json = reader.ReadLine() ?? "{}";
                    if (json.Length > MaxRequestCharacters)
                    {
                        writer.WriteLine(Error("Unity bridge request exceeded the 1 MiB limit."));
                        writer.Flush();
                        return;
                    }
                    Request request = JsonUtility.FromJson<Request>(json) ?? new Request();
                    if (!BridgeAuthorized(request.bridge_session))
                    {
                        writer.WriteLine(AuthorizationError());
                        writer.Flush();
                        return;
                    }
                    WorkItem item = new WorkItem { Json = json };
                    Pending.Enqueue(item);
                    if (!item.Completed.Wait(TimeSpan.FromSeconds(120)))
                    {
                        if (Interlocked.CompareExchange(ref item.State, 2, 0) == 0)
                            item.ResponseJson = Error("Unity command timed out before main-thread execution and was cancelled.");
                        else
                            item.ResponseJson = Error("Unity command exceeded 120 seconds after execution began; inspect the Editor before retrying.");
                    }
                    writer.WriteLine(item.ResponseJson ?? Error("Unity returned no response."));
                    writer.Flush();
                }
            }
            catch (Exception exception)
            {
                if (listener != null)
                    Debug.LogWarning("Tech Connector client request failed: " + exception.Message);
            }
            finally
            {
                InFlight.Release();
            }
        }

        private static void WriteImmediateResponse(TcpClient client, string response)
        {
            try
            {
                using (client)
                using (StreamWriter writer = new StreamWriter(client.GetStream(), new UTF8Encoding(false)))
                {
                    writer.WriteLine(response);
                    writer.Flush();
                }
            }
            catch (Exception)
            {
            }
        }

        private static string ResolveBridgeSessionPath()
        {
            string configured = (Environment.GetEnvironmentVariable("TECH_CONNECTOR_BRIDGE_SESSION_FILE") ?? "").Trim();
            if (!string.IsNullOrEmpty(configured))
                return configured;
            if (Application.platform == RuntimePlatform.WindowsEditor)
            {
                string basePath = (Environment.GetEnvironmentVariable("LOCALAPPDATA") ?? "").Trim();
                if (string.IsNullOrEmpty(basePath))
                    basePath = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
                return Path.Combine(basePath, "TechConnector", "licensing", "bridge_session.json");
            }
            if (Application.platform == RuntimePlatform.OSXEditor)
            {
                string home = Environment.GetFolderPath(Environment.SpecialFolder.Personal);
                return Path.Combine(home, "Library", "Application Support", "TechConnector", "licensing", "bridge_session.json");
            }
            string stateHome = (Environment.GetEnvironmentVariable("XDG_STATE_HOME") ?? "").Trim();
            if (string.IsNullOrEmpty(stateHome))
                stateHome = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Personal), ".local", "state");
            return Path.Combine(stateHome, "tech_connector", "licensing", "bridge_session.json");
        }

        private static bool BridgeAuthorized(string suppliedToken)
        {
            if (string.IsNullOrEmpty(suppliedToken) || string.IsNullOrEmpty(bridgeSessionPath))
                return false;
            try
            {
                BridgeSessionFile session = JsonUtility.FromJson<BridgeSessionFile>(File.ReadAllText(bridgeSessionPath));
                DateTimeOffset issuedAt;
                DateTimeOffset expiresAt;
                if (session == null
                    || session.schema != "tech_connector.bridge_session.v1"
                    || string.IsNullOrEmpty(session.session_token)
                    || session.session_token.Length < 32
                    || !DateTimeOffset.TryParse(session.issued_at, CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal | DateTimeStyles.AdjustToUniversal, out issuedAt)
                    || !DateTimeOffset.TryParse(session.expires_at, CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal | DateTimeStyles.AdjustToUniversal, out expiresAt))
                    return false;
                DateTimeOffset now = DateTimeOffset.UtcNow;
                if (issuedAt >= expiresAt || issuedAt > now || now >= expiresAt)
                    return false;
                bool hostAllowed = false;
                foreach (string host in session.hosts ?? new string[0])
                {
                    if (string.Equals((host ?? "").Trim(), "unity", StringComparison.OrdinalIgnoreCase))
                    {
                        hostAllowed = true;
                        break;
                    }
                }
                return hostAllowed && ConstantTimeEquals(session.session_token, suppliedToken);
            }
            catch (Exception)
            {
                return false;
            }
        }

        private static bool ConstantTimeEquals(string expected, string supplied)
        {
            byte[] left = Encoding.UTF8.GetBytes(expected ?? "");
            byte[] right = Encoding.UTF8.GetBytes(supplied ?? "");
            int difference = left.Length ^ right.Length;
            int length = Math.Min(left.Length, right.Length);
            for (int index = 0; index < length; index++)
                difference |= left[index] ^ right[index];
            return difference == 0;
        }

        private static string AuthorizationError()
        {
            return JsonUtility.ToJson(new Response
            {
                ok = false,
                error = "A valid local Tech Connector bridge session is required.",
                code = "bridge_authorization_required",
            });
        }

        private static void ProcessPending()
        {
            WorkItem item;
            if (Pending.TryDequeue(out item))
            {
                if (Interlocked.CompareExchange(ref item.State, 1, 0) != 0)
                {
                    item.Completed.Set();
                    return;
                }
                try
                {
                    item.ResponseJson = Dispatch(item.Json);
                }
                catch (Exception exception)
                {
                    item.ResponseJson = Error(exception.ToString());
                }
                finally
                {
                    Interlocked.Exchange(ref item.State, 3);
                    item.Completed.Set();
                }
            }
        }

        private static string Dispatch(string json)
        {
            Request request = JsonUtility.FromJson<Request>(json) ?? new Request();
            switch (request.command ?? "")
            {
                case "session.info":
                    return Success(JsonUtility.ToJson(new SessionInfo
                    {
                        project = Path.GetFileName(Directory.GetParent(Application.dataPath).FullName),
                        project_path = Directory.GetParent(Application.dataPath).FullName,
                        scene = SceneManager.GetActiveScene().path,
                        scene_handle = SceneManager.GetActiveScene().handle,
                        process_id = System.Diagnostics.Process.GetCurrentProcess().Id,
                        unity_version = Application.unityVersion,
                        active_port = activePort,
                    }));
                case "scene.snapshot":
                    return Success(BuildSceneSnapshot(request));
                case "scene.live_link_transform":
                    return Success(ApplyLiveLinkTransform(request));
                case "scene.apply_round_trip_patch":
                    return Success(ApplyRoundTripPatch(request));
                case "scene.reconstruct_procedural_feature":
                    return Success(ReconstructProceduralFeature(request));
                case "assets.import_fbx":
                    return Success(ImportFbx(request));
                case "material.create":
                    return Success(CreateMaterial(request));
                case "material.assign":
                    return Success(AssignMaterial(request));
                case "prefab.create":
                    return Success(CreatePrefab(request));
                case "scene.add_prefab":
                    return Success(AddPrefab(request));
                case "assets.inspect_import":
                    return Success(InspectImport(request));
                case "material.inspect":
                    return Success(InspectMaterial(request));
                case "material.inspect_assignment":
                    return Success(InspectAssignment(request));
                case "prefab.inspect_source":
                    return Success(InspectPrefabSource(request));
                case "scene.inspect_instance":
                    return Success(InspectInstance(request));
                case "workflow.inspect_prefab_asset":
                    return Success(InspectPrefabWorkflow(request));
                case "animation.export_controller":
                    return Success(TechConnectorAnimationExporter.ExportController(RequireText(request.filepath, "filepath")));
                default:
                    if (!string.IsNullOrEmpty(request.code))
                        return Error("Arbitrary C# evaluation is disabled. Use a typed Unity command.");
                    return Error("Unknown Unity bridge command: " + request.command);
            }
        }

        private static string ImportFbx(Request request)
        {
            string source = RequireFile(request.filepath, ".fbx");
            string destination = string.IsNullOrWhiteSpace(request.destination_path)
                ? NormalizeAssetFolder(request.destination_folder, "Assets/Models") + "/" + Path.GetFileName(source)
                : NormalizeAssetPath(request.destination_path);
            if (request.instantiate && !string.IsNullOrWhiteSpace(request.gameobject_name))
                UniqueTarget(request.gameobject_name, true);
            if (!string.Equals(Path.GetExtension(destination), ".fbx", StringComparison.OrdinalIgnoreCase))
                throw new ArgumentException("Unity FBX destination_path must end with .fbx.");
            string folder = destination.Substring(0, destination.LastIndexOf('/'));
            EnsureAssetFolder(folder);
            string absolutePath = AbsoluteAssetPath(destination);
            if (!string.Equals(source, absolutePath, StringComparison.OrdinalIgnoreCase))
                File.Copy(source, absolutePath, true);
            AssetDatabase.ImportAsset(destination, ImportAssetOptions.ForceSynchronousImport);
            UnityEngine.Object asset = AssetDatabase.LoadMainAssetAtPath(destination);
            if (asset == null)
                throw new InvalidOperationException("Unity did not import the FBX asset: " + destination);
            string objectId = "";
            if (request.instantiate)
            {
                GameObject model = asset as GameObject;
                if (model == null)
                    throw new InvalidOperationException("Imported FBX does not contain a GameObject root: " + destination);
                string objectName = string.IsNullOrWhiteSpace(request.gameobject_name) ? model.name : request.gameobject_name.Trim();
                UniqueTarget(objectName, true);
                GameObject instance = PrefabUtility.InstantiatePrefab(model) as GameObject;
                if (instance == null)
                    throw new InvalidOperationException("Unity failed to instantiate imported FBX: " + destination);
                instance.name = objectName;
                objectId = GlobalObjectId.GetGlobalObjectIdSlow(instance).ToString();
                EditorSceneManager.MarkSceneDirty(instance.scene);
            }
            return JsonUtility.ToJson(new AssetResult
            {
                asset_path = destination,
                absolute_path = absolutePath,
                name = asset.name,
                object_id = objectId,
            });
        }

        private static string CreateMaterial(Request request)
        {
            string name = RequireText(request.material_name, "material_name");
            string shaderName = string.IsNullOrWhiteSpace(request.shader_name) ? "Standard" : request.shader_name;
            Shader shader = Shader.Find(shaderName);
            if (shader == null)
                throw new InvalidOperationException("Unity shader was not found: " + shaderName);
            string path = string.IsNullOrWhiteSpace(request.destination_path)
                ? "Assets/Materials/" + SafeFileName(name) + ".mat"
                : NormalizeAssetPath(request.destination_path);
            if (!string.Equals(Path.GetExtension(path), ".mat", StringComparison.OrdinalIgnoreCase))
                path = path.TrimEnd('/') + "/" + SafeFileName(name) + ".mat";
            string folder = path.Substring(0, path.LastIndexOf('/'));
            EnsureAssetFolder(folder);
            Material material = AssetDatabase.LoadAssetAtPath<Material>(path);
            if (material == null)
            {
                material = new Material(shader) { name = name };
                AssetDatabase.CreateAsset(material, path);
            }
            else
            {
                material.shader = shader;
                material.name = name;
                EditorUtility.SetDirty(material);
            }
            AssetDatabase.SaveAssets();
            return JsonUtility.ToJson(new AssetResult { asset_path = path, absolute_path = AbsoluteAssetPath(path), name = name });
        }

        private static string AssignMaterial(Request request)
        {
            string name = RequireText(request.gameobject_name, "gameobject_name");
            string path = NormalizeAssetPath(RequireText(request.material_path, "material_path"));
            GameObject root = UniqueTarget(name);
            if (root == null)
                throw new InvalidOperationException("Scene GameObject was not found: " + name);
            Material material = AssetDatabase.LoadAssetAtPath<Material>(path);
            if (material == null)
                throw new InvalidOperationException("Material asset was not found: " + path);
            Renderer[] renderers = root.GetComponentsInChildren<Renderer>(true);
            if (renderers.Length == 0)
                throw new InvalidOperationException("No Renderer exists below GameObject: " + name);
            foreach (Renderer renderer in renderers)
                renderer.sharedMaterial = material;
            EditorSceneManager.MarkSceneDirty(root.scene);
            return JsonUtility.ToJson(new AssignmentResult { gameobject_name = name, material_path = path, renderer_count = renderers.Length });
        }

        private static string CreatePrefab(Request request)
        {
            string name = RequireText(request.gameobject_name, "gameobject_name");
            GameObject source = UniqueTarget(name);
            if (source == null)
                throw new InvalidOperationException("Scene GameObject was not found: " + name);
            string path = string.IsNullOrWhiteSpace(request.destination_path)
                ? "Assets/Prefabs/" + SafeFileName(name) + ".prefab"
                : NormalizeAssetPath(request.destination_path);
            if (!string.Equals(Path.GetExtension(path), ".prefab", StringComparison.OrdinalIgnoreCase))
                path = path.TrimEnd('/') + "/" + SafeFileName(name) + ".prefab";
            string folder = path.Substring(0, path.LastIndexOf('/'));
            EnsureAssetFolder(folder);
            GameObject prefab = PrefabUtility.SaveAsPrefabAsset(source, path);
            if (prefab == null)
                throw new InvalidOperationException("Unity failed to create prefab: " + path);
            return JsonUtility.ToJson(new AssetResult
            {
                asset_path = path,
                absolute_path = AbsoluteAssetPath(path),
                name = prefab.name,
            });
        }

        private static string AddPrefab(Request request)
        {
            string path = NormalizeAssetPath(RequireText(request.prefab_path, "prefab_path"));
            GameObject prefab = AssetDatabase.LoadAssetAtPath<GameObject>(path);
            if (prefab == null)
                throw new InvalidOperationException("Prefab asset was not found: " + path);
            string instanceName = string.IsNullOrWhiteSpace(request.instance_name) ? prefab.name : request.instance_name.Trim();
            UniqueTarget(instanceName, true);
            GameObject instance = PrefabUtility.InstantiatePrefab(prefab) as GameObject;
            if (instance == null)
                throw new InvalidOperationException("Unity failed to instantiate prefab: " + path);
            instance.name = instanceName;
            if (request.position != null && request.position.Length >= 3)
                instance.transform.position = new Vector3(request.position[0], request.position[1], request.position[2]);
            EditorSceneManager.MarkSceneDirty(instance.scene);
            return JsonUtility.ToJson(new SceneResult { object_id = GlobalObjectId.GetGlobalObjectIdSlow(instance).ToString(), name = instance.name });
        }

        // Resolve the active scene including disabled objects. A name collision must never
        // implicitly replace an unrelated object or be mistaken for the reviewed target.
        private static GameObject UniqueTarget(string name, bool creating = false)
        {
            name = RequireText(name, "scene object");
            if (creating && name.Contains("/"))
                throw new ArgumentException("Creating an object requires a single unused name.");
            GameObject match = null;
            foreach (GameObject root in SceneManager.GetActiveScene().GetRootGameObjects())
            {
                foreach (Transform item in root.GetComponentsInChildren<Transform>(true))
                {
                    string candidate = item.name;
                    if (name.Contains("/"))
                        for (Transform parent = item.parent; parent != null; parent = parent.parent)
                            candidate = parent.name + "/" + candidate;
                    if (candidate != name.TrimStart('/')) continue;
                    if (creating || match != null)
                        throw new InvalidOperationException("Scene target is occupied or ambiguous: " + name);
                    match = item.gameObject;
                }
            }
            if (match == null && !creating)
                throw new InvalidOperationException("Scene target is missing: " + name);
            return match;
        }

        [Serializable]
        private sealed class Inspection
        {
            public bool matches;
            public int count;
        }

        private static string InspectImport(Request request)
        {
            string source = RequireFile(request.filepath, ".fbx");
            string path = NormalizeAssetPath(RequireText(request.destination_path, "destination_path"));
            string target = AbsoluteAssetPath(path);
            GameObject model = AssetDatabase.LoadAssetAtPath<GameObject>(path);
            bool matches = model != null && AssetImporter.GetAtPath(path) is ModelImporter;
            if (request.instantiate)
            {
                GameObject instance = UniqueTarget(request.gameobject_name);
                matches &= PrefabUtility.GetCorrespondingObjectFromSource(instance) == model;
            }
            using (SHA256 digest = SHA256.Create())
            using (FileStream original = File.OpenRead(source))
            using (FileStream saved = File.OpenRead(target))
                matches &= BitConverter.ToString(digest.ComputeHash(original)) == BitConverter.ToString(digest.ComputeHash(saved));
            return JsonUtility.ToJson(new Inspection { matches = matches });
        }

        private static string InspectMaterial(Request request)
        {
            string name = RequireText(request.material_name, "material_name");
            string path = NormalizeAssetPath(RequireText(request.destination_path, "destination_path"));
            if (!string.Equals(Path.GetExtension(path), ".mat", StringComparison.OrdinalIgnoreCase))
                path = path.TrimEnd('/') + "/" + SafeFileName(name) + ".mat";
            Material material = AssetDatabase.LoadAssetAtPath<Material>(path);
            bool matches = material != null && material.name == name && material.shader != null
                && material.shader.name == request.shader_name && !EditorUtility.IsDirty(material)
                && AssetDatabase.GetAssetPath(material) == path && File.Exists(AbsoluteAssetPath(path));
            return JsonUtility.ToJson(new Inspection { matches = matches });
        }

        private static string InspectAssignment(Request request)
        {
            GameObject root = UniqueTarget(request.gameobject_name);
            string path = NormalizeAssetPath(RequireText(request.material_path, "material_path"));
            Material material = AssetDatabase.LoadAssetAtPath<Material>(path);
            Renderer[] renderers = root.GetComponentsInChildren<Renderer>(true);
            bool matches = material != null && renderers.Length > 0 && AssetDatabase.GetAssetPath(material) == path;
            foreach (Renderer renderer in renderers)
                matches &= renderer.sharedMaterial == material;
            return JsonUtility.ToJson(new Inspection { matches = matches, count = renderers.Length });
        }

        private static string InspectPrefabSource(Request request)
        {
#if UNITY_2022_3_OR_NEWER
            GameObject source = UniqueTarget(request.gameobject_name);
            string path = NormalizeAssetPath(RequireText(request.destination_path, "destination_path"));
            if (!string.Equals(Path.GetExtension(path), ".prefab", StringComparison.OrdinalIgnoreCase))
                path = path.TrimEnd('/') + "/" + SafeFileName(request.gameobject_name) + ".prefab";
            GameObject prefab = AssetDatabase.LoadAssetAtPath<GameObject>(path);
            bool matches = prefab != null && AssetDatabase.GetAssetPath(prefab) == path
                && File.Exists(AbsoluteAssetPath(path)) && !EditorUtility.IsDirty(prefab)
                && MatchesPrefabContents(source.transform, prefab.transform, true);
            return JsonUtility.ToJson(new Inspection { matches = matches });
#else
            throw new NotSupportedException("Prefab source comparison requires Unity 2022.3 or later.");
#endif
        }

#if UNITY_2022_3_OR_NEWER
        // The save operation names the root after the asset. Compare every child by sibling order
        // and every serialized component value except Unity's source/owner bookkeeping.
        private static bool MatchesPrefabContents(Transform source, Transform saved, bool root)
        {
            if ((!root && source.name != saved.name) || source.childCount != saved.childCount
                || source.gameObject.activeSelf != saved.gameObject.activeSelf
                || source.gameObject.layer != saved.gameObject.layer
                || source.gameObject.tag != saved.gameObject.tag
                || GameObjectUtility.GetStaticEditorFlags(source.gameObject)
                    != GameObjectUtility.GetStaticEditorFlags(saved.gameObject)) return false;
            Component[] before = source.GetComponents<Component>();
            Component[] after = saved.GetComponents<Component>();
            if (before.Length != after.Length) return false;
            for (int i = 0; i < before.Length; ++i)
            {
                if (before[i] == null || after[i] == null || before[i].GetType() != after[i].GetType()
                    || EditorUtility.IsDirty(after[i])) return false;
                using (var original = new SerializedObject(before[i]))
                using (var copy = new SerializedObject(after[i]))
                {
                    SerializedProperty field = original.GetIterator();
                    bool more = field.Next(true);
                    while (more)
                    {
                        string key = field.propertyPath;
                        bool owner = key == "m_GameObject" || key == "m_CorrespondingSourceObject"
                            || key == "m_PrefabInstance" || key == "m_PrefabAsset";
                        bool hierarchy = before[i] is Transform
                            && (key == "m_Children" || key == "m_Father" || key == "m_RootOrder");
                        if (!owner && !hierarchy)
                        {
                            SerializedProperty item = copy.FindProperty(key);
                            if (item == null || !SerializedProperty.DataEquals(field, item)) return false;
                        }
                        more = field.Next(false);
                    }
                }
            }
            for (int child = 0; child < source.childCount; ++child)
                if (!MatchesPrefabContents(source.GetChild(child), saved.GetChild(child), false)) return false;
            return true;
        }
#endif

        private static string InspectInstance(Request request)
        {
            GameObject instance = UniqueTarget(request.instance_name);
            string path = NormalizeAssetPath(RequireText(request.prefab_path, "prefab_path"));
            GameObject asset = AssetDatabase.LoadAssetAtPath<GameObject>(path);
            bool matches = asset != null && PrefabUtility.GetCorrespondingObjectFromSource(instance) == asset
                && request.position != null && request.position.Length == 3
                && Vector3.Distance(instance.transform.position,
                    new Vector3(request.position[0], request.position[1], request.position[2])) < 0.0001f;
            return JsonUtility.ToJson(new Inspection { matches = matches });
        }

        private static string InspectPrefabWorkflow(Request request)
        {
            string modelPath = NormalizeAssetPath(RequireText(request.model_path, "model_path"));
            string materialPath = NormalizeAssetPath(RequireText(request.material_path, "material_path"));
            string prefabPath = NormalizeAssetPath(RequireText(request.prefab_path, "prefab_path"));
            string instanceName = RequireText(request.instance_name, "instance_name");
            GameObject model = AssetDatabase.LoadAssetAtPath<GameObject>(modelPath);
            Material material = AssetDatabase.LoadAssetAtPath<Material>(materialPath);
            GameObject prefab = AssetDatabase.LoadAssetAtPath<GameObject>(prefabPath);
            GameObject instance = GameObject.Find(instanceName);
            bool meshImport = model != null && AssetImporter.GetAtPath(modelPath) is ModelImporter;
            Renderer[] renderers = prefab == null ? new Renderer[0] : prefab.GetComponentsInChildren<Renderer>(true);
            bool materialBindings = material != null && renderers.Length > 0;
            foreach (Renderer renderer in renderers)
                materialBindings &= renderer.sharedMaterial == material;
            bool prefabHierarchy = prefab != null && prefab.GetComponentsInChildren<Transform>(true).Length > 0;
            Vector3 expected = request.position != null && request.position.Length >= 3
                ? new Vector3(request.position[0], request.position[1], request.position[2])
                : Vector3.zero;
            bool sceneTransform = instance != null && Vector3.Distance(instance.transform.position, expected) < 0.0001f;
            return "{\"parity_checks\":{" +
                "\"mesh import settings\":" + JsonBool(meshImport) + "," +
                "\"material bindings\":" + JsonBool(materialBindings) + "," +
                "\"prefab hierarchy\":" + JsonBool(prefabHierarchy) + "," +
                "\"scene instance transform\":" + JsonBool(sceneTransform) + "}," +
                "\"model_guid\":\"" + AssetDatabase.AssetPathToGUID(modelPath) + "\"," +
                "\"material_guid\":\"" + AssetDatabase.AssetPathToGUID(materialPath) + "\"," +
                "\"prefab_guid\":\"" + AssetDatabase.AssetPathToGUID(prefabPath) + "\"}";
        }

        private static string BuildSceneSnapshot(Request request)
        {
            Scene scene = SceneManager.GetActiveScene();
            SceneSnapshot snapshot = new SceneSnapshot
            {
                scene = scene.path,
                scene_modified = scene.isDirty,
                application_version = Application.unityVersion,
                current_time = (float)EditorApplication.timeSinceStartup,
                fps = Application.targetFrameRate > 0 ? Application.targetFrameRate : 60.0f,
                selection = Array.ConvertAll(Selection.gameObjects, value => GlobalObjectId.GetGlobalObjectIdSlow(value).ToString()),
                isolation = new SnapshotIsolation
                {
                    selected_only = request.selected_only,
                    include_geometry = request.include_geometry,
                    include_materials = request.include_materials,
                },
            };
            GameObject[] objects = request.selected_only ? Selection.gameObjects : UnityEngine.Object.FindObjectsOfType<GameObject>();
            int count = Math.Min(objects.Length, Math.Max(1, request.limit));
            for (int index = 0; index < count; index++)
            {
                GameObject value = objects[index];
                Transform transform = value.transform;
                Renderer renderer = value.GetComponent<Renderer>();
                Bounds bounds = renderer == null
                    ? new Bounds(transform.position, Vector3.one * 0.1f)
                    : renderer.bounds;
                string objectId = GlobalObjectId.GetGlobalObjectIdSlow(value).ToString();
                SceneObjectInfo info = new SceneObjectInfo
                {
                    id = objectId,
                    native_id = objectId,
                    name = value.name,
                    parent_id = transform.parent == null ? "" : GlobalObjectId.GetGlobalObjectIdSlow(transform.parent.gameObject).ToString(),
                    type = renderer == null ? "game_object" : renderer.GetType().Name,
                    shape_types = renderer == null ? new[] { "game_object" } : new[] { renderer.GetType().Name, "renderer" },
                    bbox = BoundsArray(bounds),
                    position = Vector(transform.position),
                    translation = Vector(transform.position),
                    rotation = Vector(transform.eulerAngles),
                    rotation_order = "unity_quaternion",
                    rotation_quaternion = QuaternionArray(transform.rotation),
                    scale = Vector(transform.lossyScale),
                    world_matrix = RowMatrix(transform.localToWorldMatrix),
                    active = value.activeInHierarchy,
                    visible = value.activeInHierarchy && (renderer == null || renderer.enabled),
                };
                foreach (Component component in value.GetComponents<Component>())
                {
                    if (component == null)
                        continue;
                    info.components.Add(new ComponentInfo
                    {
                        type = component.GetType().FullName,
                        native_id = GlobalObjectId.GetGlobalObjectIdSlow(component).ToString(),
                    });
                }
                Mesh mesh = ResolveSceneMesh(value, renderer);
                if (mesh != null)
                {
                    string meshAssetPath = AssetDatabase.GetAssetPath(mesh);
                    if (!string.IsNullOrWhiteSpace(meshAssetPath))
                    {
                        info.source_asset_path = meshAssetPath;
                        info.source_asset_absolute_path = AbsoluteAssetPath(meshAssetPath);
                    }
                }
                if (request.include_geometry && mesh != null)
                    info.geometry = CaptureMeshGeometry(mesh);
                if (request.include_materials && renderer != null)
                {
                    CaptureRendererMaterials(renderer, info);
                    CaptureMaterialFaceAssignments(mesh, info);
                }
                snapshot.objects.Add(info);
            }
            return JsonUtility.ToJson(snapshot);
        }

        private static string ReconstructProceduralFeature(Request request)
        {
            if (!GlobalObjectId.TryParse(request.source_native_id ?? "", out GlobalObjectId globalId))
                throw new InvalidOperationException("Invalid Unity procedural reconstruction identity.");
            GameObject target = GlobalObjectId.GlobalObjectIdentifierToObjectSlow(globalId) as GameObject;
            if (target == null) throw new InvalidOperationException("Unity procedural reconstruction target no longer exists.");
            string feature = (request.feature ?? "").ToLowerInvariant();
            string domain = feature.Contains("shader") ? "material" : feature.Contains("visual") || feature.Contains("component") ? "rig" : feature;
            Undo.IncrementCurrentGroup();
            int undoGroup = Undo.GetCurrentGroup();
            Undo.SetCurrentGroupName("Tech Connector Procedural Reconstruction");
            try
            {
                ApplyGraphPatch(target, domain, request.native_payload_json ?? "");
                EditorUtility.SetDirty(target);
                EditorSceneManager.MarkSceneDirty(target.scene);
                Undo.CollapseUndoOperations(undoGroup);
            }
            catch
            {
                Undo.RevertAllDownToGroup(undoGroup);
                throw;
            }
            return "{\"feature\":\"" + feature.Replace("\"", "") + "\",\"reconstructed\":true}";
        }

        private static Vector3 LiveLinkVector(float[] values, string field)
        {
            if (values == null || values.Length != 3)
                throw new ArgumentException(field + " needs three numbers.");
            foreach (float value in values)
                if (float.IsNaN(value) || float.IsInfinity(value))
                    throw new ArgumentException(field + " must be finite.");
            return new Vector3(values[0], values[1], values[2]);
        }

        private static string ApplyLiveLinkTransform(Request request)
        {
            Scene scene = SceneManager.GetActiveScene();
            if (!scene.IsValid() || !scene.isLoaded || EditorApplication.isPlayingOrWillChangePlaymode
                || request.expected_process_id != System.Diagnostics.Process.GetCurrentProcess().Id
                || request.expected_scene_handle != scene.handle
                || !string.Equals(request.source_path, scene.path, StringComparison.Ordinal))
                throw new InvalidOperationException("The active Unity editor or scene changed. Reconnect Live Link.");

            string name = request.gameobject_name;
            RequireText(name, "gameobject_name");
            Vector3 position = LiveLinkVector(request.position, "position");
            Quaternion rotation = Quaternion.Euler(LiveLinkVector(request.rotation, "rotation"));
            Vector3 scale = LiveLinkVector(request.scale, "scale");
            GameObject target = null;
            foreach (GameObject candidate in UnityEngine.Object.FindObjectsOfType<GameObject>())
            {
                if (candidate.scene != scene || !string.Equals(candidate.name, name, StringComparison.Ordinal))
                    continue;
                if (target != null)
                    throw new InvalidOperationException("More than one active GameObject has that name.");
                target = candidate;
            }
            if (target == null)
                throw new InvalidOperationException("The requested GameObject is absent from the active scene.");

            // Live Link updates a single transform, never saves the scene or changes the selection.
            Transform node = target.transform;
            Undo.RecordObject(node, "Tech Connector Live Link");
            node.SetPositionAndRotation(position, rotation);
            node.localScale = scale;
            if (PrefabUtility.IsPartOfPrefabInstance(node))
                PrefabUtility.RecordPrefabInstancePropertyModifications(node);
            EditorSceneManager.MarkSceneDirty(scene);
            if (Vector3.Distance(node.position, position) > 0.0001f || Quaternion.Angle(node.rotation, rotation) > 0.1f
                || Vector3.Distance(node.localScale, scale) > 0.0001f)
                throw new InvalidOperationException("The Unity transform did not match the requested values.");
            return JsonUtility.ToJson(new LiveLinkResult { name = target.name, scene_handle = scene.handle, verified = true });
        }

        [Serializable]
        private sealed class LiveLinkResult
        {
            public string name;
            public int scene_handle;
            public bool verified;
        }

        private static string ApplyRoundTripPatch(Request request)
        {
            Scene scene = SceneManager.GetActiveScene();
            string expectedPath = (request.source_path ?? "").Replace('\\', '/');
            string activePath = (scene.path ?? "").Replace('\\', '/');
            if (!string.IsNullOrWhiteSpace(expectedPath) && !string.Equals(expectedPath, activePath, StringComparison.OrdinalIgnoreCase))
                throw new InvalidOperationException("The active Unity scene does not match the captured round-trip source.");
            if (scene.isDirty)
                throw new InvalidOperationException("The Unity scene has unsaved changes; save or resolve them before write-back.");
            if (!string.IsNullOrWhiteSpace(activePath) && request.expected_source_size > 0)
            {
                string absolute = AbsoluteAssetPath(activePath);
                if (!File.Exists(absolute) || new FileInfo(absolute).Length != request.expected_source_size)
                    throw new InvalidOperationException("The Unity source scene changed after conversion.");
            }
            RoundTripOperation[] operations = request.operations ?? new RoundTripOperation[0];
            Undo.IncrementCurrentGroup();
            int undoGroup = Undo.GetCurrentGroup();
            Undo.SetCurrentGroupName("Tech Connector Round Trip " + (request.transaction_id ?? ""));
            int applied = 0;
            try
            {
                foreach (RoundTripOperation operation in operations)
                {
                    if (operation == null || string.IsNullOrWhiteSpace(operation.source_native_id))
                        throw new InvalidOperationException("A round-trip operation has no source identity.");
                    if (!GlobalObjectId.TryParse(operation.source_native_id, out GlobalObjectId globalId))
                        throw new InvalidOperationException("Invalid Unity source identity: " + operation.source_native_id);
                    GameObject value = GlobalObjectId.GlobalObjectIdentifierToObjectSlow(globalId) as GameObject;
                    if (value == null)
                        throw new InvalidOperationException("Unity source object no longer exists: " + operation.source_native_id);
                    RoundTripChanges changes = operation.changes ?? new RoundTripChanges();
                    Undo.RecordObject(value.transform, "TC transform write-back");
                    Undo.RecordObject(value, "TC visibility write-back");
                    if (changes.has_world_matrix)
                    {
                        if (changes.world_matrix == null || changes.world_matrix.Length != 16)
                            throw new InvalidOperationException("Unity world_matrix must contain 16 values.");
                        Matrix4x4 matrix = ColumnMatrix(changes.world_matrix);
                        value.transform.position = matrix.GetColumn(3);
                        value.transform.rotation = matrix.rotation;
                        value.transform.localScale = matrix.lossyScale;
                    }
                    else if (changes.has_translation)
                    {
                        if (changes.translation == null || changes.translation.Length < 3)
                            throw new InvalidOperationException("Unity translation must contain three values.");
                        value.transform.position = new Vector3(changes.translation[0], changes.translation[1], changes.translation[2]);
                    }
                    if (changes.has_visible)
                        value.SetActive(changes.visible);
                    if (changes.has_topology_positions)
                    {
                        Mesh mesh = ResolveSceneMesh(value, value.GetComponent<Renderer>());
                        if (mesh == null || changes.topology_positions == null || changes.topology_positions.Length != mesh.vertexCount * 3)
                            throw new InvalidOperationException("Unity topology patch must preserve the existing vertex count.");
                        Undo.RecordObject(mesh, "TC topology position write-back");
                        Vector3[] vertices = new Vector3[mesh.vertexCount];
                        for (int index = 0; index < vertices.Length; index++)
                            vertices[index] = new Vector3(
                                changes.topology_positions[index * 3],
                                changes.topology_positions[index * 3 + 1],
                                changes.topology_positions[index * 3 + 2]);
                        mesh.vertices = vertices;
                        mesh.RecalculateBounds();
                    }
                    if (changes.has_topology_mesh)
                    {
                        Mesh mesh = ResolveSceneMesh(value, value.GetComponent<Renderer>());
                        ApplyTopologyMesh(mesh, changes.topology_mesh);
                    }
                    ApplyAnimationCurves(value, changes.animation_curves);
                    ApplyMaterialParameters(value, changes.material_parameters);
                    ApplyRigAttributes(value, changes.rig_attributes);
                    ApplyGraphPatch(value, "material", changes.material_graph_json);
                    ApplyGraphPatch(value, "rig", changes.rig_graph_json);
                    EditorUtility.SetDirty(value);
                    applied++;
                }
                EditorSceneManager.MarkSceneDirty(scene);
                Undo.CollapseUndoOperations(undoGroup);
            }
            catch
            {
                Undo.RevertAllDownToGroup(undoGroup);
                throw;
            }
            return "{\"transaction_id\":\"" + (request.transaction_id ?? "") + "\",\"applied\":" + applied.ToString(CultureInfo.InvariantCulture) + "}";
        }

        private static void ApplyAnimationCurves(GameObject value, RoundTripAnimationCurve[] curves)
        {
            foreach (RoundTripAnimationCurve row in curves ?? new RoundTripAnimationCurve[0])
            {
                AnimationClip clip = AssetDatabase.LoadAssetAtPath<AnimationClip>(row.clip_path ?? "");
                if (clip == null)
                    throw new InvalidOperationException("Animation write-back requires a valid clip_path: " + (row.clip_path ?? ""));
                Type componentType = ResolveUnityType(row.component_type);
                if (componentType == null || string.IsNullOrWhiteSpace(row.attribute))
                    throw new InvalidOperationException("Animation binding is incomplete for " + (row.attribute ?? "<empty>"));
                Undo.RecordObject(clip, "TC animation curve write-back");
                Keyframe[] keys = Array.ConvertAll(row.keys ?? new RoundTripKeyframe[0], key =>
                {
                    Keyframe result = new Keyframe(key.frame / Math.Max(clip.frameRate, 0.0001f), key.value, key.in_tangent, key.out_tangent);
                    result.inWeight = key.in_weight;
                    result.outWeight = key.out_weight;
                    result.weightedMode = WeightedMode.Both;
                    return result;
                });
                AnimationCurve curve = new AnimationCurve(keys);
                if (Enum.TryParse(row.pre_wrap_mode, true, out WrapMode pre)) curve.preWrapMode = pre;
                if (Enum.TryParse(row.post_wrap_mode, true, out WrapMode post)) curve.postWrapMode = post;
                AnimationUtility.SetEditorCurve(clip, EditorCurveBinding.FloatCurve(row.relative_path ?? "", componentType, row.attribute), curve);
                EditorUtility.SetDirty(clip);
            }
        }

        private static void ApplyMaterialParameters(GameObject value, RoundTripNamedValue[] values)
        {
            Renderer renderer = value.GetComponent<Renderer>();
            if ((values == null || values.Length == 0)) return;
            if (renderer == null) throw new InvalidOperationException("Material parameters require a Renderer.");
            Material[] materials = renderer.sharedMaterials;
            foreach (RoundTripNamedValue row in values)
            {
                string[] parts = (row.name ?? "").Split(new[] { '/' }, 2);
                int slot = parts.Length == 2 && int.TryParse(parts[0], out int parsed) ? parsed : 0;
                string property = parts.Length == 2 ? parts[1] : parts[0];
                if (slot < 0 || slot >= materials.Length || materials[slot] == null || !materials[slot].HasProperty(property))
                    throw new InvalidOperationException("Unknown material parameter: " + (row.name ?? ""));
                Material material = materials[slot];
                Undo.RecordObject(material, "TC material parameter write-back");
                float[] numbers = row.numbers ?? new float[0];
                if (row.kind == "number" && numbers.Length > 0) material.SetFloat(property, numbers[0]);
                else if (row.kind == "vector" && numbers.Length >= 4) material.SetVector(property, new Vector4(numbers[0], numbers[1], numbers[2], numbers[3]));
                else if (row.kind == "vector" && numbers.Length >= 3) material.SetVector(property, new Vector4(numbers[0], numbers[1], numbers[2], 0));
                else if (row.kind == "string")
                {
                    Texture texture = AssetDatabase.LoadAssetAtPath<Texture>(row.text ?? "");
                    if (texture == null) throw new InvalidOperationException("Material texture asset was not found: " + (row.text ?? ""));
                    material.SetTexture(property, texture);
                }
                else throw new InvalidOperationException("Unsupported material value for " + (row.name ?? ""));
                EditorUtility.SetDirty(material);
            }
        }

        private static void ApplyRigAttributes(GameObject value, RoundTripNamedValue[] values)
        {
            foreach (RoundTripNamedValue row in values ?? new RoundTripNamedValue[0])
            {
                string[] parts = (row.name ?? "").Split(new[] { '/' }, 2);
                if (parts.Length != 2) throw new InvalidOperationException("Rig attributes use ComponentType/propertyPath names.");
                Type type = ResolveUnityType(parts[0]);
                Component component = type == null ? null : value.GetComponent(type);
                if (component == null) throw new InvalidOperationException("Rig component was not found: " + parts[0]);
                Undo.RecordObject(component, "TC rig attribute write-back");
                SerializedObject serialized = new SerializedObject(component);
                SerializedProperty property = serialized.FindProperty(parts[1]);
                if (property == null) throw new InvalidOperationException("Rig property was not found: " + row.name);
                AssignSerializedValue(property, row);
                serialized.ApplyModifiedProperties();
            }
        }

        private static void AssignSerializedValue(SerializedProperty property, RoundTripNamedValue row)
        {
            float[] numbers = row.numbers ?? new float[0];
            if (property.propertyType == SerializedPropertyType.Boolean) property.boolValue = row.boolean;
            else if (property.propertyType == SerializedPropertyType.Integer && numbers.Length > 0) property.intValue = (int)numbers[0];
            else if (property.propertyType == SerializedPropertyType.Float && numbers.Length > 0) property.floatValue = numbers[0];
            else if (property.propertyType == SerializedPropertyType.String) property.stringValue = row.text ?? "";
            else if (property.propertyType == SerializedPropertyType.Vector2 && numbers.Length >= 2) property.vector2Value = new Vector2(numbers[0], numbers[1]);
            else if (property.propertyType == SerializedPropertyType.Vector3 && numbers.Length >= 3) property.vector3Value = new Vector3(numbers[0], numbers[1], numbers[2]);
            else if (property.propertyType == SerializedPropertyType.Vector4 && numbers.Length >= 4) property.vector4Value = new Vector4(numbers[0], numbers[1], numbers[2], numbers[3]);
            else throw new InvalidOperationException("Unsupported serialized rig property type: " + property.propertyType);
        }

        private static void ApplyGraphPatch(GameObject value, string domain, string graphJson)
        {
            if (string.IsNullOrWhiteSpace(graphJson)) return;
            if (!GraphPatchHandlers.TryGetValue(domain, out GraphPatchHandler handler))
                throw new InvalidOperationException("No registered " + domain + " graph reconstruction handler is available.");
            if (!handler(value, graphJson, out string error))
                throw new InvalidOperationException(error ?? (domain + " graph reconstruction failed."));
        }

        private static Type ResolveUnityType(string name)
        {
            if (string.IsNullOrWhiteSpace(name)) return null;
            Type direct = Type.GetType(name, false);
            if (direct != null) return direct;
            foreach (Assembly assembly in AppDomain.CurrentDomain.GetAssemblies())
            {
                Type found = assembly.GetType(name, false);
                if (found != null) return found;
            }
            return null;
        }

        private static void ApplyTopologyMesh(Mesh mesh, RoundTripTopologyMesh patch)
        {
            if (mesh == null || patch == null) throw new InvalidOperationException("Topology replacement requires an existing Mesh.");
            if (!string.Equals(TopologySignature(mesh), patch.expected_topology_sha256 ?? "", StringComparison.OrdinalIgnoreCase))
                throw new InvalidOperationException("Mesh connectivity changed after capture; refusing topology replacement.");
            if (patch.positions == null || patch.positions.Length == 0 || patch.positions.Length % 3 != 0)
                throw new InvalidOperationException("Topology positions must contain XYZ triples.");
            int vertexCount = patch.positions.Length / 3;
            if (patch.indices == null || patch.face_sizes == null || patch.face_sizes.Length == 0)
                throw new InvalidOperationException("Topology replacement requires indices and face sizes.");
            List<int> triangles = new List<int>();
            int cursor = 0;
            foreach (int faceSize in patch.face_sizes)
            {
                if (faceSize < 3 || cursor + faceSize > patch.indices.Length)
                    throw new InvalidOperationException("Topology face sizes do not match the index buffer.");
                int root = patch.indices[cursor];
                for (int corner = 1; corner + 1 < faceSize; corner++)
                {
                    int a = patch.indices[cursor + corner];
                    int b = patch.indices[cursor + corner + 1];
                    if (root < 0 || a < 0 || b < 0 || root >= vertexCount || a >= vertexCount || b >= vertexCount)
                        throw new InvalidOperationException("Topology index is outside the vertex buffer.");
                    triangles.Add(root); triangles.Add(a); triangles.Add(b);
                }
                cursor += faceSize;
            }
            if (cursor != patch.indices.Length) throw new InvalidOperationException("Topology index buffer has trailing entries.");
            Vector3[] vertices = new Vector3[vertexCount];
            for (int index = 0; index < vertexCount; index++)
                vertices[index] = new Vector3(patch.positions[index * 3], patch.positions[index * 3 + 1], patch.positions[index * 3 + 2]);
            Undo.RecordObject(mesh, "TC mesh topology write-back");
            mesh.Clear();
            mesh.vertices = vertices;
            mesh.triangles = triangles.ToArray();
            if (patch.normals != null && patch.normals.Length == vertexCount * 3)
            {
                Vector3[] normals = new Vector3[vertexCount];
                for (int index = 0; index < vertexCount; index++) normals[index] = new Vector3(patch.normals[index * 3], patch.normals[index * 3 + 1], patch.normals[index * 3 + 2]);
                mesh.normals = normals;
            }
            else mesh.RecalculateNormals();
            if (patch.uvs != null && patch.uvs.Length == vertexCount * 2)
            {
                Vector2[] uvs = new Vector2[vertexCount];
                for (int index = 0; index < vertexCount; index++) uvs[index] = new Vector2(patch.uvs[index * 2], patch.uvs[index * 2 + 1]);
                mesh.uv = uvs;
            }
            mesh.RecalculateBounds();
            EditorUtility.SetDirty(mesh);
        }

        private static string TopologySignature(Mesh mesh)
        {
            StringBuilder source = new StringBuilder("{\"faces\":[");
            bool first = true;
            for (int submesh = 0; submesh < mesh.subMeshCount; submesh++)
            {
                int[] indices = mesh.GetTriangles(submesh, true);
                for (int index = 0; index + 2 < indices.Length; index += 3)
                {
                    if (!first) source.Append(',');
                    first = false;
                    source.Append('[').Append(indices[index]).Append(',').Append(indices[index + 1]).Append(',').Append(indices[index + 2]).Append(']');
                }
            }
            source.Append("],\"vertex_count\":").Append(mesh.vertexCount).Append('}');
            using (SHA256 sha = SHA256.Create())
            {
                byte[] hash = sha.ComputeHash(Encoding.UTF8.GetBytes(source.ToString()));
                return BitConverter.ToString(hash).Replace("-", "").ToLowerInvariant();
            }
        }

        private static Mesh ResolveSceneMesh(GameObject value, Renderer renderer)
        {
            SkinnedMeshRenderer skinned = renderer as SkinnedMeshRenderer;
            if (skinned != null)
                return skinned.sharedMesh;
            MeshFilter filter = value.GetComponent<MeshFilter>();
            return filter == null ? null : filter.sharedMesh;
        }

        private static GeometryInfo CaptureMeshGeometry(Mesh mesh)
        {
            if (mesh == null || mesh.vertexCount <= 0 || mesh.vertexCount > 2000000)
                return null;
            Vector3[] sourceVertices = mesh.vertices;
            Vector3[] sourceNormals = mesh.normals;
            Vector2[] sourceUvs = mesh.uv;
            List<int> indices = new List<int>();
            for (int submesh = 0; submesh < mesh.subMeshCount; submesh++)
            {
                int[] submeshIndices = mesh.GetTriangles(submesh, true);
                indices.AddRange(submeshIndices);
            }
            if (indices.Count < 3 || indices.Count > 6000000)
                return null;
            float[] vertices = new float[sourceVertices.Length * 3];
            for (int index = 0; index < sourceVertices.Length; index++)
            {
                vertices[index * 3] = sourceVertices[index].x;
                vertices[index * 3 + 1] = sourceVertices[index].y;
                vertices[index * 3 + 2] = sourceVertices[index].z;
            }
            float[] normals = new float[sourceNormals.Length * 3];
            for (int index = 0; index < sourceNormals.Length; index++)
            {
                normals[index * 3] = sourceNormals[index].x;
                normals[index * 3 + 1] = sourceNormals[index].y;
                normals[index * 3 + 2] = sourceNormals[index].z;
            }
            float[] uvs = new float[sourceUvs.Length * 2];
            for (int index = 0; index < sourceUvs.Length; index++)
            {
                uvs[index * 2] = sourceUvs[index].x;
                uvs[index * 2 + 1] = sourceUvs[index].y;
            }
            return new GeometryInfo
            {
                vertices_f32 = vertices,
                indices = indices.ToArray(),
                normals_f32 = normals,
                uvs_f32 = uvs,
            };
        }

        private static void CaptureMaterialFaceAssignments(Mesh mesh, SceneObjectInfo info)
        {
            if (mesh == null || info.material_assignments == null)
                return;
            int faceOffset = 0;
            for (int slot = 0; slot < mesh.subMeshCount; slot++)
            {
                int faceCount = mesh.GetTriangles(slot, true).Length / 3;
                if (slot < info.material_assignments.Count)
                {
                    int[] indices = new int[faceCount];
                    for (int index = 0; index < faceCount; index++)
                        indices[index] = faceOffset + index;
                    info.material_assignments[slot].face_indices = indices;
                }
                faceOffset += faceCount;
            }
        }

        private static void CaptureRendererMaterials(Renderer renderer, SceneObjectInfo info)
        {
            Material[] materials = renderer.sharedMaterials ?? new Material[0];
            for (int slotIndex = 0; slotIndex < materials.Length; slotIndex++)
            {
                Material material = materials[slotIndex];
                if (material == null)
                    continue;
                string assetPath = AssetDatabase.GetAssetPath(material);
                string materialId = string.IsNullOrWhiteSpace(assetPath)
                    ? material.GetInstanceID().ToString()
                    : AssetDatabase.AssetPathToGUID(assetPath);
                Color color = ReadMaterialColor(material);
                MaterialInfo materialInfo = new MaterialInfo
                {
                    name = material.name,
                    source_material_id = materialId,
                    source_shader = material.shader == null ? "unknown" : material.shader.name,
                    color = ColorArray(color),
                    roughness = 1.0f - ReadFloat(material, new[] { "_Smoothness", "_Glossiness" }, 0.5f),
                    metalness = ReadFloat(material, new[] { "_Metallic" }, 0.0f),
                    specular = ReadColor(material, new[] { "_SpecColor" }, Color.gray).maxColorComponent,
                    opacity = color.a,
                    emission_color = ColorArray(ReadColor(material, new[] { "_EmissionColor" }, Color.black)),
                };
                AddTextureBinding(material, materialInfo, "base_color", new[] { "_BaseMap", "_BaseColorMap", "_MainTex" }, "sRGB - Texture");
                AddTextureBinding(material, materialInfo, "normal", new[] { "_BumpMap", "_NormalMap" }, "Raw");
                AddTextureBinding(material, materialInfo, "metalness", new[] { "_MetallicGlossMap", "_MaskMap" }, "Raw");
                AddTextureBinding(material, materialInfo, "specular_roughness", new[] { "_SpecGlossMap", "_MaskMap" }, "Raw");
                AddTextureBinding(material, materialInfo, "emission_color", new[] { "_EmissionMap" }, "sRGB - Texture");
                AddTextureBinding(material, materialInfo, "opacity", new[] { "_BaseMap", "_MainTex" }, "Raw");
                info.materials.Add(materialInfo);
                info.material_assignments.Add(new MaterialAssignmentInfo
                {
                    material_id = materialId,
                    slot_index = slotIndex,
                });
            }
        }

        private static void AddTextureBinding(
            Material material,
            MaterialInfo target,
            string channel,
            string[] propertyNames,
            string colorSpace)
        {
            foreach (string propertyName in propertyNames)
            {
                if (!material.HasProperty(propertyName))
                    continue;
                Texture texture = material.GetTexture(propertyName);
                if (texture == null)
                    continue;
                string assetPath = AssetDatabase.GetAssetPath(texture);
                if (string.IsNullOrWhiteSpace(assetPath))
                    continue;
                target.textures.Add(new TextureBindingInfo
                {
                    channel = channel,
                    path = AbsoluteAssetPath(assetPath),
                    color_space = colorSpace,
                    source_channel = propertyName,
                });
                return;
            }
        }

        private static Color ReadMaterialColor(Material material)
        {
            return ReadColor(material, new[] { "_BaseColor", "_Color" }, Color.gray);
        }

        private static Color ReadColor(Material material, string[] propertyNames, Color fallback)
        {
            foreach (string propertyName in propertyNames)
                if (material.HasProperty(propertyName))
                    return material.GetColor(propertyName);
            return fallback;
        }

        private static float ReadFloat(Material material, string[] propertyNames, float fallback)
        {
            foreach (string propertyName in propertyNames)
                if (material.HasProperty(propertyName))
                    return material.GetFloat(propertyName);
            return fallback;
        }

        private static float[] BoundsArray(Bounds value)
        {
            return new[] { value.min.x, value.min.y, value.min.z, value.max.x, value.max.y, value.max.z };
        }

        private static float[] ColorArray(Color value)
        {
            return new[] { value.r, value.g, value.b, value.a };
        }

        [Serializable]
        private sealed class AssetResult { public string asset_path; public string absolute_path; public string name; public string object_id; }
        [Serializable]
        private sealed class AssignmentResult { public string gameobject_name; public string material_path; public int renderer_count; }
        [Serializable]
        private sealed class SceneResult { public string object_id; public string name; }

        private static float[] Vector(Vector3 value)
        {
            return new[] { value.x, value.y, value.z };
        }

        private static float[] QuaternionArray(Quaternion value)
        {
            return new[] { value.x, value.y, value.z, value.w };
        }

        private static float[] RowMatrix(Matrix4x4 value)
        {
            return new[]
            {
                value.m00, value.m10, value.m20, value.m30,
                value.m01, value.m11, value.m21, value.m31,
                value.m02, value.m12, value.m22, value.m32,
                value.m03, value.m13, value.m23, value.m33,
            };
        }

        private static Matrix4x4 ColumnMatrix(float[] rowMajor)
        {
            Matrix4x4 value = new Matrix4x4();
            for (int row = 0; row < 4; row++)
                for (int column = 0; column < 4; column++)
                    value[column, row] = rowMajor[row * 4 + column];
            return value;
        }

        private static string JsonBool(bool value)
        {
            return value ? "true" : "false";
        }

        private static string RequireFile(string value, string extension)
        {
            string path = Path.GetFullPath(RequireText(value, "filepath"));
            if (!File.Exists(path))
                throw new FileNotFoundException("Source file was not found.", path);
            if (!string.Equals(Path.GetExtension(path), extension, StringComparison.OrdinalIgnoreCase))
                throw new ArgumentException("Expected a " + extension + " file.");
            return path;
        }

        private static string RequireText(string value, string name)
        {
            if (string.IsNullOrWhiteSpace(value))
                throw new ArgumentException(name + " is required.");
            return value.Trim();
        }

        private static string NormalizeAssetFolder(string value, string fallback)
        {
            string path = string.IsNullOrWhiteSpace(value) ? fallback : value;
            path = NormalizeAssetPath(path).TrimEnd('/');
            if (Path.HasExtension(path))
                path = path.Substring(0, path.LastIndexOf('/'));
            return path;
        }

        private static string NormalizeAssetPath(string value)
        {
            string path = value.Replace('\\', '/').Trim();
            if (path != "Assets" && !path.StartsWith("Assets/", StringComparison.Ordinal))
                throw new ArgumentException("Unity asset paths must begin with Assets: " + path);
            if (path.Contains(".."))
                throw new ArgumentException("Unity asset paths cannot contain '..'.");
            return path;
        }

        private static void EnsureAssetFolder(string folder)
        {
            string current = "Assets";
            string[] parts = folder.Split('/');
            for (int index = 1; index < parts.Length; index++)
            {
                string next = current + "/" + parts[index];
                if (!AssetDatabase.IsValidFolder(next))
                    AssetDatabase.CreateFolder(current, parts[index]);
                current = next;
            }
        }

        private static string AbsoluteAssetPath(string assetPath)
        {
            string projectRoot = Directory.GetParent(Application.dataPath).FullName;
            return Path.Combine(projectRoot, assetPath.Replace('/', Path.DirectorySeparatorChar));
        }

        private static string SafeFileName(string value)
        {
            foreach (char invalid in Path.GetInvalidFileNameChars())
                value = value.Replace(invalid, '_');
            return value;
        }

        private static string Success(string result)
        {
            return JsonUtility.ToJson(new Response { ok = true, result = result ?? "" });
        }

        private static string Error(string message)
        {
            return JsonUtility.ToJson(new Response { ok = false, error = message ?? "Unknown Unity bridge error." });
        }

        private static void WritePortFile(int port)
        {
            try
            {
                string root = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
                string folder = Path.Combine(root, "TA_AI_Studio_MCPHost");
                Directory.CreateDirectory(folder);
                File.WriteAllText(Path.Combine(folder, "unity_port.txt"), port.ToString());
            }
            catch (Exception exception)
            {
                Debug.LogWarning("Tech Connector could not write the Unity port file: " + exception.Message);
            }
        }
    }
}
#endif
