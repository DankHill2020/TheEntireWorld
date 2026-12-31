#ifndef TC_RUNTIME_CORE_H
#define TC_RUNTIME_CORE_H

#include "tc_drivetrain_types.h"
#include "tc_graph_runtime.h"
#include "tc_gamepad_input.h"
#include "tc_world_streaming.h"
#include "tc_job_system.h"
#include "tc_effects.h"
#include "tc_fracture.h"
#include "tc_deformers.h"

#include <cstdint>
#include <cmath>
#include <algorithm>
#include <array>
#include <filesystem>
#include <deque>
#include <map>
#include <memory>
#include <optional>
#include <set>
#include <span>
#include <string>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>

namespace tc::runtime {

using EntityId = std::uint32_t;

// Normalize save paths for Win32 file APIs, including temporary and backup
// sidecars that may extend beyond MAX_PATH. Other platforms retain the path.
std::filesystem::path save_io_path(const std::filesystem::path& path);

struct Transform {
    WorldVector3 position{};
    TcGraphVector3 rotation{};
    TcGraphVector3 scale{1.0F, 1.0F, 1.0F};
    // Physical poses use the solver's XYZ axes. Preserve legacy ZXY for existing art.
    bool use_physics_rotation{false};
};

enum class GroundKind { dry, mud, dirt, snow, ice, wet_paint, sand };
enum class TrackShape { left_foot, right_foot, tire };

struct GroundSurface {
    GroundKind kind{GroundKind::dry};
    double grip{1.}, depth_m{}, opacity{}, lifetime{1.}, transfer_m{};
    WorldVector3 color{};
};

// The renderer only reads the evaluated world-space pose. The local pose
// keeps a mark attached to its receiver even when a platform turns.
inline constexpr std::size_t maximum_ground_tracks = 1024;
struct GroundTrack {
    EntityId receiver{}, source{};
    WorldVector3 center{}, normal{}, forward{}, color{};
    double width{}, length{}, opacity{}, depth_m{}, tread_phase{}, slip{}, age{}, lifetime{};
    GroundKind kind{GroundKind::dry};
    TrackShape shape{TrackShape::tire};
    bool transfer{};
    WorldVector3 local_center{}, local_normal{}, local_forward{};
    double initial_opacity{};
    std::uint64_t sequence{};
};

struct ContactTrail {
    GroundSurface residue{};
    double remaining_m{}, phase{};
    EntityId receiver{};
    WorldVector3 anchor{}, last_point{};
    bool touching{};
};

// Optional SURFACE_V1 or SURFACE_V2. Kept outside the legacy draw constants so a scene that
// uses only basic materials has no per-draw procedural data to upload. Each
// group occupies one 16-byte cbuffer row in the detail pixel shaders.
struct SurfaceDetail {
    float pattern, scale, detail, angle;
    TcGraphVector3 accent;
    float variation;
    float wear, wetness, fuzz, pile;
    float thread_width, compression, thickness, scatter;
    float toon, bands, softness, rim;
    TcGraphVector3 shadow;
    float halftone;
    float ink, highlight, freckles, seed;
    // Rotation and translation for the UV frame are computed once at load.
    float cosine, sine, offset_u, offset_v;
    float speed{}, intensity{1}, width{.35F}, phase{};

    [[nodiscard]] bool animated() const noexcept {
        return speed!=0 && (pattern==9 || pattern==10 || pattern==11 || pattern==14);
    }
    [[nodiscard]] bool luminous_card() const noexcept { return pattern==11 || pattern==14; }
};
static_assert(sizeof(SurfaceDetail)==9*16);

struct Renderable {
    std::string mesh_asset;
    std::string material_asset;
    std::string base_color_texture;
    std::string normal_texture;
    std::string roughness_texture;
    std::string metallic_texture;
    std::string emission_texture;
    std::string wrinkle_forehead_texture;
    std::string wrinkle_eye_texture;
    std::string wrinkle_mouth_texture;
    std::string skin_binding;
    TcGraphVector3 base_color{0.18F, 0.62F, 0.82F};
    float metallic{0.0F};
    float roughness{0.45F};
    bool casts_shadow{true};
    // Runtime shading data is kept on the renderable so authored materials,
    // the Garden preview, and packaged players share one surface contract.
    std::string shading_model{"pbr"};
    float subsurface_weight{0.0F};
    TcGraphVector3 subsurface_color{1.0F, 0.61F, 0.53F};
    float clear_coat{0.0F};
    float clear_coat_roughness{0.1F};
    float sheen{0.0F};
    float anisotropy{0.0F};
    float transmission{0.0F};
    float ior{1.5F};
    float pupil_radius{0.34F};
    float pupil_min_radius{0.16F};
    float pupil_max_radius{0.58F};
    float pupil_adaptation_speed{2.5F};
    float limbus_strength{0.0F};
    float iris_parallax{0.0F};
    float caustic_strength{0.0F};
    float micro_normal_strength{0.0F};
    float detail_normal_strength{0.0F};
    float skin_primary_specular{0.0F};
    float skin_secondary_specular{0.0F};
    float skin_secondary_roughness{0.24F};
    float authored_micro_normal_strength{0.0F};
    float authored_detail_normal_strength{0.0F};
    float authored_subsurface_weight{0.0F};
    float authored_caustic_strength{0.0F};
    float authored_clear_coat_roughness{0.1F};
    float authored_pupil_radius{0.34F};
    float wrinkle_forehead_weight{0.0F};
    float wrinkle_eye_weight{0.0F};
    float wrinkle_mouth_weight{0.0F};
    std::string surface_role;
    std::string character_surface_quality;
    std::string character_surface_fallback;
    std::uint32_t character_texture_limit{0};
    float maximum_draw_distance{0.0F};
    float minimum_draw_distance{0.0F};
    // Root-pinned Groom displacement is evaluated in the vertex shader from
    // the authored root-to-tip UV. The runtime updates only this bounded
    // vector, avoiding per-frame strand buffers and allocator churn.
    TcGraphVector3 groom_displacement{};
    TcGraphVector3 groom_previous_displacement{};
    bool hide_inside_camera_owner{false};
    WorldVector3 tire_up{};
    double tire_deflection{}, tire_radius{}; // metres
    std::shared_ptr<const SurfaceDetail> surface_detail{};
    std::shared_ptr<struct MaterialLayerStack> material_layers{};
    TcGraphVector3 emissive_radiance{};
};

// One geometry owner. The layer bindings add surface attributes only, never
// another transform, collision shape, skin cluster or shadow caster.
struct MaterialLayer {
    Renderable material;
    std::vector<std::array<float,4>> mask;
    std::vector<float> field;
    std::uint32_t field_side{};
    std::uint64_t field_revision{};
    std::shared_ptr<struct MaterialFieldState> state{};
    std::shared_ptr<struct MaterialAnimation> motion{};
    std::shared_ptr<struct MaterialAnimation> mask_motion{};
    std::shared_ptr<const std::string> custom_shader{};
    bool custom_volume{};
    bool custom_animated{};
    bool compiled_mask{};
};
struct MaterialLayerStack {
    std::vector<MaterialLayer> layers;
};

struct GroomCollisionSphere {
    std::string joint_id;
    WorldVector3 local_center{};
    double radius{0.08};
};

struct GroomCollisionSdf {
    std::string joint_id;
    WorldVector3 local_center{};
    WorldVector3 half_extents{0.25, 0.25, 0.25};
    std::array<std::uint32_t, 3> dimensions{2U, 2U, 2U};
    // Content-addressed fields are shared by all spatial Groom clusters that
    // reference them. Runtime sampling is read-only and allocation-free.
    std::shared_ptr<const std::vector<float>> distances;
};

struct GroomSimulation {
    std::string solver{"angular_spring"};
    float bend_stiffness{0.12F};
    float damping{0.12F};
    float gravity_scale{0.12F};
    float maximum_displacement{0.18F};
    float collision_radius{0.08F};
    bool enabled{true};
    bool initialized{false};
    WorldVector3 previous_position{};
    WorldVector3 previous_velocity{};
    WorldVector3 displacement{};
    WorldVector3 velocity{};
    WorldVector3 representative_tip{};
    std::vector<GroomCollisionSphere> collision_spheres;
    std::vector<GroomCollisionSdf> collision_sdfs;
};

struct CharacterSurfaceLodParameters {
    std::string quality;
    std::string fallback;
    std::string shading_model;
    float subsurface_weight{0.0F};
    float transmission{0.0F};
    float iris_parallax{0.0F};
    float caustic_strength{0.0F};
    float micro_normal_strength{0.0F};
    float detail_normal_strength{0.0F};
    float wrinkle_forehead_weight{0.0F};
    float wrinkle_eye_weight{0.0F};
    float wrinkle_mouth_weight{0.0F};
};

CharacterSurfaceLodParameters resolve_character_surface_lod(
    const Renderable& material, double camera_distance_m);

int resolve_facial_lod_level(double camera_distance_m, bool distance_available = true) noexcept;

// A repeating kinematic journey between the authored transform and an offset.
// Both stops have a real dwell interval so walkers can cross on solid ground.
struct ShuttleMotion {
    WorldVector3 offset{};
    double travel_seconds{}, dwell_seconds{};
    double elapsed{}, fraction{}, remaining{};
    int stop{-1};
};

struct RigidBody {
    WorldVector3 velocity{};
    WorldVector3 angular_velocity{};
    double mass{1.0};
    float restitution{0.2F};
    float linear_damping{0.01F};
    float angular_damping{0.05F};
    float gravity_scale{1.0F};
    WorldVector3 inertia_diagonal{1.0, 1.0, 1.0};
    double sleep_timer{0.0};
    bool dynamic{true};
    bool kinematic{false};
    bool continuous_collision{false};
    bool allow_sleep{true};
    bool sleeping{false};
    std::optional<ShuttleMotion> shuttle;
};

// Optional chassis-local parallel wishbones, steering rack and CV shafts.
struct VehicleLinkage {
    double arm_length{}, upright_height{}, steering_arm{}, steering_inset{};
    double shaft_length{}, maximum_plunge{}, maximum_inboard_angle{}, maximum_outboard_angle{};
    double rack_travel{};
    double upper_arm_length{}, static_camber{}, caster{};
};

struct VehicleLink {
    enum Kind : std::size_t { upper_arm, lower_arm, tie_rod, halfshaft };
    static constexpr std::array<const char*, 4> names{"upper_arm", "lower_arm", "tie_rod", "halfshaft"};
    Kind kind{};
    std::string mesh_binding;
    EntityId mesh_entity{};
};

// Vehicle definition v1 uses chassis-local metres (+X right, +Y up, +Z forward).
// Each wheel owns a stable identity through cooking, physics and mesh animation.
struct TirePatch {
    double width{}, length{}, area{}, load{};
};

struct VehicleWheel {
    std::string wheel_id;
    WorldVector3 mount_position{};
    double radius{0.34}, suspension_rest_length{0.32}, suspension_travel{0.18};
    double spring_stiffness{32000.0}, spring_damping{4200.0};
    bool steerable{false}, driven{true};
    double brake_torque{1800.0};
    std::string axle{"rear"}, collision_mask{"world_static"}, mesh_binding;

    EntityId mesh_entity{}, contact_entity{};
    std::uint32_t layer_mask{0xFFFFFFFFU};
    bool static_only{true}, handbrake_axle{}, grounded{};
    WorldVector3 mount_world{}, center_world{}, contact_point{}, contact_normal{};
    double suspension_length{}, compression{}, suspension_force{}, drive_force{}, brake_force{};
    // Angles in radians, angular velocity in radians per second.
    double steering_angle{}, spin_angle{}, angular_velocity{};
    double steering_base{}, previous_length{}, rack_offset{};
    std::vector<VehicleLink> links;
    bool has_previous_length{};
    TireState tire{};
    double camber{};
    double radial_stiffness{}, deflection{}, force_radius{}, abs_pressure{1.}, abs_input_pressure{1.};
    std::size_t drive_group{};
    double pressure_kpa{}, reference_pressure_kpa{}, tire_width{};
    int patch_hits{}, force_patch_hits{};
    TirePatch footprint{};
    ContactTrail trail{};
    double ground_grip{1.};
    EntityId force_ground{};
    // Force-step contact frame, shared by the slip controller and tire solve.
    WorldVector3 lever{}, tire_right{}, tire_forward{};
    double road_camber{}, longitudinal{}, lateral{};
};

struct VehicleRig {
    double mass{1350.0}, maximum_steer_angle{32.0}, engine_force{8500.0};
    double rolling_resistance{0.015}, aerodynamic_drag{0.34}, anti_roll_stiffness{7500.0};
    WorldVector3 center_of_mass_offset{0.0, -0.35, 0.0};
    std::vector<VehicleWheel> wheels;
    std::optional<VehicleLinkage> linkage;
    std::vector<std::pair<std::size_t, std::size_t>> axle_pairs;
    std::size_t driven_count{};
    double throttle{}, steering{}, brake{}, handbrake{}, maximum_speed{};
    std::optional<DrivetrainSettings> drivetrain;
    DrivetrainState gearbox{};
    std::optional<AbsSettings> abs;
    std::optional<TractionControlSettings> traction_control;
    std::optional<TorqueSplitSettings> torque_split;
    struct DrivenAxle { std::size_t count{}; double mean{}; };
    std::vector<DrivenAxle> driven_axles;
    double step_seconds{};
};

enum class ColliderShape : std::uint8_t { box, sphere, capsule, convex_hull, triangle_mesh, compound };

struct CookedCollisionChild {
    ColliderShape shape{ColliderShape::box};
    WorldVector3 translation{};
    std::array<float, 4> rotation{0.0F, 0.0F, 0.0F, 1.0F};
    WorldVector3 half_extents{0.5, 0.5, 0.5};
    double radius{0.5};
    double half_height{0.5};
};

struct CookedCollisionAsset {
    ColliderShape shape{ColliderShape::triangle_mesh};
    WorldVector3 bounds_min{};
    WorldVector3 bounds_max{};
    std::vector<WorldVector3> vertices;
    std::vector<std::array<std::uint32_t, 3>> triangles;
    std::vector<CookedCollisionChild> children;
};

enum class PhysicsJointType : std::uint8_t {
    fixed, ball, hinge, slider, distance, spring, cone_twist, six_dof
};

// Immutable rest geometry lets different actors share a source without
// accumulating displacement or changing each other's collision surfaces.
struct TerrainWave {
    double amplitude{}, wavelength{}, period{};
    double direction_x{1.0}, direction_z{}, phase{};
    std::shared_ptr<const CookedCollisionAsset> rest;
    bool surface_grid{}; // One UV tile and shared normals on a generated wave sheet.
};

// Optional finite-depth, Y-up fluid occupying the region below a wave mesh.
// SI density, depth, horizontal current and angular decay. Drag and wake
// strength are dimensionless. Unbound waves remain ordinary solid terrain.
struct WaterSettings {
    double density{1000}, depth{4}, drag{1}, angular_damping{2};
    double flow_x{}, flow_z{}, wake_strength{.35};
};
struct WaterContact {
    EntityId body{}, surface{};
    WorldVector3 center{}; // world-space centre of displacement
    double surface_y{}, submerged{}, displaced_m3{}, lift_newtons{}, relative_speed{};
};
struct WaterRipple {
    EntityId body{};
    double x{}, z{}, started{}, amplitude{}, width{};
};

struct Collider {
    WorldVector3 half_extents{0.5, 0.5, 0.5};
    bool trigger{false};
    ColliderShape shape{ColliderShape::box};
    double radius{0.5};
    double half_height{0.5};
    WorldVector3 center_offset{};
    bool world_up{false};
    std::uint32_t layer{1U};
    std::uint32_t mask{0xFFFFFFFFU};
    float friction{0.5F};
    float restitution{0.2F};
    std::string collision_asset;
    std::shared_ptr<const CookedCollisionAsset> cooked;
    std::size_t physical_binding{}; // One-based index, validated on each lookup.
    std::shared_ptr<const TerrainWave> terrain_wave;
    double terrain_seconds{};
    std::uint64_t terrain_revision{};
    std::shared_ptr<const MeshDeformerStack> mesh_deformers;
    std::shared_ptr<const WaterSettings> water;
};

WorldVector3 collider_world_center(const Transform& transform, const Collider& collider);
WorldVector3 collider_world_half_extents(const Transform& transform, const Collider& collider);

struct PhysicsContact {
    EntityId first{0};
    EntityId second{0};
    WorldVector3 point{};
    WorldVector3 normal{};
    double penetration{0.0};
    bool trigger{false};
};

struct PhysicsRayHit {
    EntityId entity{0};
    WorldVector3 point{};
    WorldVector3 normal{};
    double distance{0.0};
};

struct PhysicsSweepHit {
    EntityId entity{0};
    WorldVector3 point{};
    WorldVector3 normal{};
    double distance{0.0};
    double fraction{1.0};
    double penetration{0.0};
    bool start_penetrating{false};
};

struct CharacterMoveResult {
    WorldVector3 position{};
    WorldVector3 remaining_delta{};
    std::vector<PhysicsSweepHit> hits;
    int iterations{0};
    bool started_penetrating{false};
};

struct PhysicsJoint {
    std::string id;
    PhysicsJointType type{PhysicsJointType::fixed};
    EntityId first{0};
    EntityId second{0};
    WorldVector3 first_anchor{};
    WorldVector3 second_anchor{};
    WorldVector3 axis{1.0, 0.0, 0.0};
    double minimum_limit{0.0};
    double maximum_limit{0.0};
    double stiffness{1.0};
    double damping{0.1};
    double motor_target_velocity{0.0};
    double motor_maximum_force{0.0};
    double break_force{0.0};
    double break_torque{0.0};
    double rest_distance{0.0};
    WorldVector3 rest_rotation{};
    std::array<double, 4> rest_orientation{0.0, 0.0, 0.0, 1.0};
    WorldVector3 accumulated_linear_impulse{};
    WorldVector3 accumulated_angular_impulse{};
    WorldVector3 linear_lower_limit{};
    WorldVector3 linear_upper_limit{};
    WorldVector3 angular_lower_limit{};
    WorldVector3 angular_upper_limit{};
    WorldVector3 linear_spring_stiffness{};
    WorldVector3 linear_spring_damping{};
    WorldVector3 angular_spring_stiffness{};
    WorldVector3 angular_spring_damping{};
    WorldVector3 linear_drive_velocity{};
    WorldVector3 angular_drive_velocity{};
    WorldVector3 linear_drive_maximum_force{};
    WorldVector3 angular_drive_maximum_force{};
    bool extended_six_dof{false};
    bool limits_enabled{false};
    bool motor_enabled{false};
    bool collision_enabled{false};
    bool enabled{true};
    bool broken{false};
};

struct PhysicsJointDiagnostic {
    std::string joint_id;
    WorldVector3 first_anchor{};
    WorldVector3 second_anchor{};
    double position_error{0.0};
    double applied_force{0.0};
    bool broken{false};
};

struct ParticlePhysics {
    double radius_meters{1.0e-9};
    double charge_coulombs{0.0};
    double lennard_jones_epsilon_joules{0.0};
    double lennard_jones_sigma_meters{1.0e-9};
    double rest_density_kg_per_m3{1000.0};
    double viscosity_pascal_seconds{0.001};
    double pressure_stiffness{2000.0};
    bool thermal_motion{true};
};

struct Camera {
    float field_of_view_degrees{55.0F};
    float near_plane{0.05F};
    float far_plane{5000.0F};
    bool active{true};
    WorldVector3 look_at{0.0, 1.0, 0.0};
};

enum class LightType { directional, point, spot };

struct DirectionalLight {
    LightType type{LightType::directional};
    TcGraphVector3 direction{-0.4F, -1.0F, -0.25F};
    TcGraphVector3 color{1.0F, 0.95F, 0.85F};
    float intensity{4.0F};
    bool casts_shadow{true};
    float angular_radius_degrees{0.266F};
    float range{10.0F};
    float inner_cone_degrees{24.0F};
    float outer_cone_degrees{36.0F};
    bool enabled{true};
};

struct EntityAttachment {
    EntityId parent{0U};
    WorldVector3 local_position{};
    TcGraphVector3 local_rotation{};
    bool inherit_rotation{true};
};

struct ReflectionProbe {
    std::string environment_texture;
    TcGraphVector3 half_extents{5.0F, 5.0F, 5.0F};
    float intensity{1.0F};
    int priority{0};
};

struct AssetRecord {
    std::string id;
    std::string type;
    std::filesystem::path source;
    std::string content_hash;
    bool builtin{false};
};

struct GraphGuard {
    std::string variable;
    std::string comparison;
    double value{0.0};
};

struct GraphInstruction {
    std::string node_id;
    std::string operation;
    std::vector<std::string> arguments;
    std::string source_file;
    int source_line{0};
    std::vector<GraphGuard> guards;
};

using Matrix4 = std::array<double, 16>;

struct SkeletonJoint {
    std::string id;
    std::string name;
    int parent_index{-1};
    Matrix4 rest_local{};
    Matrix4 local{};
    Matrix4 world{};
};

struct Skeleton {
    std::string id;
    std::size_t declared_joint_count{0};
    std::vector<SkeletonJoint> joints;
    std::unordered_map<std::string, std::size_t> joint_indices;
    // Stored as resolved joint indices on the rig so pose copies inherit
    // the mapping without sharing any live contacts or solver history.
    using LegChains = std::array<std::array<std::size_t, 3>, 2>;
    std::optional<LegChains> foot_lock_chains;

    bool valid_leg_chains(const LegChains& chains) const {
        for (const auto& [thigh, knee, ankle] : chains) {
            if (thigh >= knee || knee >= ankle || ankle >= joints.size() ||
                joints[knee].parent_index != static_cast<int>(thigh) ||
                joints[ankle].parent_index != static_cast<int>(knee)) return false;
        }
        const int pelvis = joints[chains[0][0]].parent_index;
        return pelvis >= 0 && chains[0][0] != chains[1][0] &&
               pelvis == joints[chains[1][0]].parent_index;
    }
};

Matrix4 sampled_joint_local(const SkeletonJoint& joint, const Skeleton& skeleton);

struct AnimationKey {
    double frame{0.0};
    double value{0.0};
    std::string interpolation{"auto"};
};

struct AnimationCurve {
    std::string joint_id;
    std::string attribute;
    double layer_weight{1.0};
    bool additive{false};
    std::vector<AnimationKey> keys;
};

struct AnimationEvent { double frame{1.0}; std::string name; };

struct AnimationClip {
    std::string id;
    std::string name;
    std::string skeleton_id;
    double start_frame{1.0};
    double end_frame{1.0};
    double frame_rate{24.0};
    bool looping{true};
    double reference_speed{0.0};
    double direction_degrees{0.0};
    double stance_fraction{0.5};
    std::vector<AnimationEvent> events;
    std::vector<AnimationCurve> curves;
    std::vector<std::vector<Matrix4>> pose_frames;
};

struct SkinBinding {
    std::string id;
    std::string mesh_id;
    std::string skeleton_id;
    std::string deformation_mode{"linear_blend_skinning"};
    std::size_t vertex_count{0};
    std::size_t maximum_influences{0};
    std::vector<std::string> joint_ids;
    std::string inverse_bind_asset;
    std::string rest_positions_asset;
    std::string influence_offsets_asset;
    std::string joint_indices_asset;
    std::string weights_asset;
};

struct MorphDelta {
    std::uint32_t vertex{0};
    TcGraphVector3 offset{};
};

struct MorphFrame {
    double weight{1.0};
    std::vector<MorphDelta> deltas;
};

struct MorphAnimationKey {
    double frame{0.0};
    double value{0.0};
};

struct MorphTarget {
    std::string deformer_id;
    std::string id;
    std::string mesh_id;
    std::size_t vertex_count{0};
    double weight{0.0};
    double animation_weight{0.0};
    double minimum{-1.0};
    double maximum{1.0};
    std::vector<MorphFrame> frames;
    std::vector<MorphAnimationKey> animation_keys;
};

struct FacialControlOutput {
    std::string target_id;
    double scale{1.0};
    std::string combine{"add"};
};

struct FacialControl {
    std::string rig_id;
    std::string deformer_id;
    std::string id;
    double minimum{0.0};
    double maximum{1.0};
    double value{0.0};
    std::vector<FacialControlOutput> outputs;
};

// Only values are instance data. Definitions, bind data and morph deltas
// stay shared, including when a character wears several skinned sections.
struct FacialPose {
    EntityId actor{};
    std::vector<double> controls;
    std::vector<double> weights;
    std::vector<double> animation_weights;
    std::unordered_map<std::string, double> resolved;
    // Only corrected locals are needed when grounding recomposes the pelvis subtree.
    std::vector<std::pair<std::size_t, Matrix4>> joint_overrides;
    int lod_level{};
};

struct FacialJointDriver {
    std::string rig_id;
    std::string control_id;
    std::string joint_id;
    TcGraphVector3 translation{};
    TcGraphVector3 rotation{};
    TcGraphVector3 scale{};
    double weight{1.0};
    std::string curve{"smoothstep"};
    int lod_tier{2};
};

struct OralCavityProfile {
    std::string rig_id;
    double width_m{0.065};
    double height_m{0.028};
    double depth_m{0.085};
    double minimum_clearance_m{0.0015};
    std::vector<std::string> tongue_joint_ids;
};

struct PhysicalAnimationBinding {
    std::string skeleton_id;
    std::string joint_id;
    EntityId body{0};
    double pose_drive_strength{0.8};
    double damping{0.5};
    double maximum_force{10000.0};
    double physics_blend{1.0};
    double muscle_strength{1.0};
    double ragdoll_weight{1.0};
    // Zero preserves legacy continuously-driven, skeleton-space bodies.
    EntityId character_root{};
};

enum class RagdollPhase { active, entering, ragdoll, recovering, getting_up };

struct RagdollDiagnostic {
    std::string skeleton_id;
    EntityId character_root{0};
    RagdollPhase phase{RagdollPhase::active};
    double phase_alpha{1.0};
    double effective_muscle_strength{1.0};
    double effective_physics_blend{0.0};
    bool movement_locked{false};
    bool face_up{true};
    std::string get_up_variant{"face_up"};
    std::string selected_get_up_clip;
    WorldVector3 recovery_position{};
    bool procedural_get_up{false};
};

struct RuntimeProfile {
    double frame_ms{0.0};
    double foot_placement_ms{0.0};
    double graph_ms{0.0};
    double facial_joint_ms{0.0};
    double facial_gaze_ms{0.0};
    std::uint64_t facial_gaze_solves{0};
    std::size_t facial_driver_candidates{0};
    std::size_t facial_active_drivers{0};
    int facial_lod_level{0};
    std::size_t facial_oral_contact_profiles{0};
    std::size_t facial_oral_contact_corrections{0};
    double groom_simulation_ms{0.0};
    std::size_t groom_simulated_entities{0};
    std::size_t groom_collision_corrections{0};
    std::size_t groom_collision_sdf_fields{0};
    std::size_t groom_collision_sdf_bytes{0};
    std::size_t event_backlog{0};
    std::uint64_t event_log_pruned{0};
    double event_compaction_ms{0.0};
    double physics_ms{0.0};
    double physics_integration_ms{0.0};
    double physics_joint_ms{0.0};
    double physics_collision_ms{0.0};
    int physics_joint_iterations{0};
    double maximum_joint_position_error{0.0};
    std::size_t entities{0};
    std::size_t draw_calls{0};
    std::size_t broadphase_pairs{0};
    std::size_t collision_contacts{0};
    std::size_t character_sweep_queries{0};
    std::size_t character_sweep_hits{0};
    std::size_t solver_islands{0};
    std::size_t sleeping_bodies{0};
    std::size_t job_worker_count{0};
    std::uint64_t job_tasks_submitted{0};
    std::uint64_t job_tasks_completed{0};
    std::size_t job_peak_queued{0};
    std::size_t parallel_collider_count{0};
    double streaming_ms{0.0};
    std::size_t streaming_resident_cells{0};
    std::size_t streaming_queued_cells{0};
    std::size_t streaming_loaded_cells{0};
    std::size_t streaming_unloaded_cells{0};
    std::size_t streaming_dropped_requests{0};
    double streaming_resident_memory_mb{0.0};
    std::size_t streaming_io_pending{0};
    std::size_t streaming_io_completed{0};
    std::size_t streaming_io_failed{0};
    std::size_t streaming_io_cancelled{0};
    std::uint64_t streaming_io_bytes{0};
};

struct RenderSettings {
    std::string upscaler{"native"};
    std::string quality{"native"};
    float render_scale{1.0F};
    float exposure{1.0F};
    float sharpness{0.2F};
    std::string environment_texture;
    float environment_intensity{1.0F};
    bool dynamic_resolution{false};
    float minimum_render_scale{0.5F};
    float maximum_render_scale{1.0F};
    float target_frame_ms{16.6667F};
    std::string lighting_model{"physically_based"};
    std::string global_illumination{"probe"};
    TcGraphVector3 sky_color{0.08F, 0.18F, 0.42F};
    TcGraphVector3 ground_color{0.025F, 0.035F, 0.045F};
    float indirect_intensity{1.0F};
    float toon_bands{4.0F};
    float rim_intensity{0.15F};
    bool dynamic_diffuse_gi{false};
    float dynamic_gi_intensity{0.35F};
    float dynamic_gi_distance{12.0F};
    int maximum_dynamic_gi_sources{8};
    bool atmosphere_enabled{true};
    float atmosphere_density{1.0F};
    float atmospheric_haze{1.0F};
    float horizon_falloff{4.0F};
    int output_width{1920};
    int output_height{1080};
    std::string texture_filter{"linear"};
    bool integer_scale{false};
    bool motion_blur{true};
    float bloom_intensity{0.14F};
    float bloom_threshold{1.05F};
    float color_saturation{1.05F};
    float color_contrast{1.04F};
    float vignette_intensity{0.07F};
    bool realistic_sky{true};
    float cloud_coverage{0.42F};
    float cloud_density{0.72F};
    float cloud_scale{1.35F};
    float cloud_speed{0.018F};
    TcGraphVector3 horizon_color{0.47F, 0.50F, 0.60F};
    std::string tone_mapper{"classic"};
    int palette_limit{0};
    bool ordered_dithering{false};
    float contact_occlusion{0.0F};
    bool pixel_sky{false};
    bool sky_lighting{false};
    float reflection_strength{1.0F};
    float distance_fog{0.0F};
    bool skybox_visible{true};
    float skybox_rotation{0.0F};
    std::string weather{"clear"};
    float weather_intensity{0.7F};
    float wind_speed{1.5F};
    float surface_wetness{0.0F};
    bool screen_space_reflections{false};
    bool screen_space_bounce{false};
    bool weather_shelter{false};
    float initial_snow_cover{0.0F};
    float snow_accumulation_seconds{0.0F};
};

struct SimulationSettings {
    std::string domain{"everyday"};
    double meters_per_world_unit{1.0};
    double time_scale{1.0};
    WorldVector3 gravity_meters_per_second_squared{0.0, -9.80665, 0.0};
    double fixed_timestep_seconds{1.0 / 120.0};
    int maximum_substeps{8};
    double render_origin_threshold_world_units{10000.0};
    double gravity_softening_meters{1.0};
    bool floor_enabled{true};
    double temperature_kelvin{293.15};
    double medium_viscosity_pascal_seconds{0.001};
    double relative_permittivity{1.0};
    std::uint64_t random_seed{1};
    double long_range_approximation_theta{0.6};
    int joint_solver_iterations{12};
    int contact_solver_iterations{4};
    double shock_propagation_factor{0.35};
    double sleep_linear_threshold{0.05};
    double sleep_angular_threshold{0.05};
    double sleep_delay_seconds{0.5};
};

struct NavigationSettings {
    bool enabled{false};
    double minimum_x{-50.0};
    double minimum_z{-50.0};
    double maximum_x{50.0};
    double maximum_z{50.0};
    double cell_size{0.5};
    double agent_radius{0.35};
    std::size_t tile_size_cells{16U};
};

struct NavigationArea {
    std::string name;
    double minimum_x{};
    double minimum_z{};
    double maximum_x{};
    double maximum_z{};
    double traversal_cost{1.0};
    int priority{};
};

struct NavigationLink {
    std::string name;
    WorldVector3 start{};
    WorldVector3 end{};
    double traversal_cost{1.0};
    bool bidirectional{true};
    std::string traversal_mode{"walk"};
    double traversal_impulse{0.0};
    double traversal_duration{0.0};
    double traversal_height{0.0};
};

struct NavigationAgentProfile {
    double radius{-1.0};
    bool allow_walk_links{true};
    bool allow_jump_links{true};
    bool allow_teleport_links{true};
    bool allow_climb_links{true};
    bool allow_vault_links{true};
    std::unordered_set<std::string> excluded_areas;
    std::unordered_map<std::string, double> area_costs;
    bool avoidance_enabled{true};
    double avoidance_horizon{1.5};
    double avoidance_weight{1.0};
    int avoidance_priority{50};
    double avoidance_radius_multiplier{1.0};
};

class World;

// A support is a bounded plane. On a triangle the two projected axes are
// barycentric gradients. Boxes retain their original orthonormal frame.
struct CrowdFloor {
    WorldVector3 top, normal, along, across;
    double half_x, half_z;
    EntityId entity{};
    double thickness{};
    bool triangle{};
    std::uint32_t source_triangle{};
    double min_x{}, min_z{}, max_x{}, max_z{};
    bool supports(double x, double z, double& y) const {
        const double dx = x - top.x, dz = z - top.z;
        if (triangle) {
            const double u = dx * along.x + dz * along.z;
            const double v = dx * across.x + dz * across.z;
            if (u < -1.e-7 || v < -1.e-7 || u + v > 1.0000001) return false;
        }
        const double dy = -(normal.x * dx + normal.z * dz) / normal.y;
        if (!triangle && (std::abs(dx * along.x + dy * along.y + dz * along.z) > half_x + 1.e-6 ||
            std::abs(dx * across.x + dy * across.y + dz * across.z) > half_z + 1.e-6)) return false;
        y = top.y + dy;
        return true;
    }
    bool span(const WorldVector3& a, const WorldVector3& b, double& lo, double& hi) const;
};

// Large decks are kept once. Dense terrain is queried in local XZ bins,
// including all overlapping layers. Build only when geometry changes.
struct WalkSurfaceIndex {
    std::vector<CrowdFloor> faces;
    // Moving boxes update independently of the static terrain bins.
    std::vector<CrowdFloor> decks;
    bool layered{};
    void clear();
    void add_mesh(EntityId id, const Transform& transform, const Collider& collider);
    void build();
    bool refresh_meshes(const World&, bool* motion_only = nullptr, bool water_only = false);
    bool refit_terrain(const WalkSurfaceIndex& terrain);
    bool matches(EntityId id, const Transform& transform, const Collider& collider) const;

    template<class F> void visit(double x, double z, F&& fn) const {
        for (const auto& face : decks) fn(face);
        if (bins.empty() && !grid_width) {
            for (const auto& face : faces) fn(face);
            return;
        }
        for (auto i : large) fn(faces[i]);
        const auto* bin = find_bin(cell(x), cell(z));
        if (bin) for (auto i : *bin) {
            const auto& f=faces[i];
            if (x>=f.min_x && x<=f.max_x && z>=f.min_z && z<=f.max_z) fn(f);
        }
    }
    template<class F> void visit_bounds(double x0, double z0, double x1, double z1, F&& fn) const {
        for (const auto& face : decks) fn(face);
        const auto inspect = [&](const CrowdFloor& face) {
            if (face.min_x <= x1 && face.max_x >= x0 && face.min_z <= z1 && face.max_z >= z0) fn(face);
        };
        const auto a=cell(x0), b=cell(z0), c=cell(x1), d=cell(z1);
        if ((bins.empty() && !grid_width) || (double(c)-a+1)*(double(d)-b+1) > double(faces.size())) {
            for (const auto& face : faces) inspect(face);
            return;
        }
        for (auto i : large) inspect(faces[i]);
        for (int x=a; x<=c; ++x) for (int z=b; z<=d; ++z) {
            const auto* bin = find_bin(x, z);
            if (!bin) continue;
            for (auto i : *bin) {
                const auto& face=faces[i];
                if ((x==a || cell(face.min_x)==x) && (z==b || cell(face.min_z)==z)) inspect(face);
            }
        }
    }
private:
    double inverse_cell{.5};
    int cell(double v) const {
        return static_cast<int>(std::floor(std::clamp(v*inverse_cell,-1.e9,1.e9)));
    }
    static std::uint64_t key(int x, int z) {
        return (std::uint64_t(std::uint32_t(x)) << 32) | std::uint32_t(z);
    }
    struct MeshState {
        std::shared_ptr<const CookedCollisionAsset> asset;
        Transform transform;
        WorldVector3 offset;
        std::shared_ptr<const TerrainWave> wave;
        std::size_t first_face{}, count{};
    };
    bool refit_wave(MeshState& state, const Collider& collider);
    bool same_frame(EntityId id, const Transform&, const Collider&) const;
    std::unordered_map<EntityId, MeshState> sources;
    // Nearby triangles can address cells directly. Keep sparse lookup for
    // separated meshes whose combined bounds would require a large grid.
    using FaceBin = std::vector<std::size_t>;
    std::unordered_map<std::uint64_t, FaceBin> bins;
    std::vector<FaceBin> grid;
    int grid_x{}, grid_z{}, grid_width{}, grid_depth{};
    std::size_t grid_index(int x, int z) const {
        return std::size_t(x-grid_x)*grid_depth + (z-grid_z);
    }
    const FaceBin* find_bin(int x, int z) const {
        if (grid_width) {
            if (x<grid_x || x>=grid_x+grid_width || z<grid_z || z>=grid_z+grid_depth) return nullptr;
            return &grid[grid_index(x,z)];
        }
        const auto found = bins.find(key(x,z));
        return found == bins.end() ? nullptr : &found->second;
    }
    std::vector<std::size_t> large;
};

struct DeckCrossing {
    EntityId from{}, to{};
    int departure{}, arrival{};
    WorldVector3 entrance{}, exit{};
};

struct CrowdNavigation {
    bool waiting_for_deck{}, moving_ground_goal{};
    double authored_height{};
    EntityId target{};
    double distance_travelled{}, target_distance{}, radius{};
    double ground_height{}, slope_degrees{}, ground_offset{};
    bool follows_terrain{};
    EntityId support_id{}, goal_platform{};
    double agent_height{1.8}, carried_distance{};
    WorldVector3 support_local_position{}, goal_local_position{}, goal_position{};
    Transform initial_platform{};
    std::size_t avoidance_steps{}, path_plans{}, remaining_waypoints{};
    bool arrived{}, failed{};
};

struct NavigationWaypoint {
    WorldVector3 point{};
    std::string link_name;
    std::string traversal_mode{"walk"};
    double traversal_impulse{0.0};
    double traversal_duration{0.0};
    double traversal_height{0.0};
    double traversal_elapsed{0.0};
    WorldVector3 traversal_start{};
    bool traversal_original_kinematic{false};
    bool traversal_started{false};
};

struct NavigationGridCache {
    bool initialized{false};
    double minimum_x{};
    double minimum_z{};
    double maximum_x{};
    double maximum_z{};
    double cell_size{};
    double agent_radius{};
    std::size_t columns{};
    std::size_t rows{};
    std::size_t tile_size_cells{16U};
    std::vector<std::uint8_t> blocked;
    std::unordered_map<EntityId, std::array<std::size_t, 4>> obstacle_cells;
    std::unordered_map<EntityId, std::array<double, 18>> obstacle_geometry;
    std::uint64_t revision{};
    std::size_t last_rebuilt_tiles{};
};

struct BehaviorCondition {
    std::string variable;
    std::string comparison{"equal"};
    double value{0.0};
};

struct BehaviorNode {
    std::string id;
    std::string kind{"action"};
    double action{0.0};
    double utility{0.0};
    std::vector<std::string> children;
    std::vector<BehaviorCondition> conditions;
};

struct BehaviorTree {
    std::string id;
    std::string actor;
    std::string root;
    std::unordered_map<std::string, BehaviorNode> nodes;
};

struct EnvironmentQueryGenerator {
    std::string kind{"navigation_obstacle_edges"};
    double radius{12.0};
    std::size_t count{16U};
    double offset{0.75};
};

struct EnvironmentQueryTest {
    std::string kind{"cover"};
    std::string reference;
    double weight{1.0};
    double ideal{0.0};
    bool require{false};
};

struct EnvironmentQuery {
    std::string id;
    std::string actor;
    std::string target;
    std::string result_mode{"best"};
    std::vector<EnvironmentQueryGenerator> generators;
    std::vector<EnvironmentQueryTest> tests;
};

struct VolumeTransfer {
    bool heat{};
    float low{}, high{1};
    TcGraphVector3 tint{1,1,1};
    float opacity{1}, emission{};
};

// Cell-centred volume shared across runtime snapshots. Source files
// are planar float32, this is the compact interleaved GPU upload image.
struct ScientificVolume {
    WorldVector3 center{}, size{};
    float extinction{};
    std::array<std::uint32_t, 3> dimensions{};
    unsigned channels{};
    std::vector<std::uint16_t> samples;
    std::vector<float> times;  // Empty for a single static volume.
    bool visible{true};
    static constexpr std::size_t max_layers=16;
    std::vector<VolumeTransfer> transfer_layers;
};

// One immutable solver publication. Placement and appearance always come
// from the baked domain, which remains available for instant restoration.
struct LiveVolumeFrame {
    std::array<std::uint32_t,3> dimensions{};
    std::vector<std::uint16_t> samples;
};

struct MaterialAnimation;

class World {
public:
    EntityId create_entity(std::string stable_name);
    bool destroy_entity(EntityId entity);
    [[nodiscard]] EntityId find_entity(const std::string& stable_name) const;
    [[nodiscard]] const std::vector<EntityId>& entities() const noexcept;
    [[nodiscard]] const std::string& name(EntityId entity) const;
    [[nodiscard]] bool entity_resident(EntityId entity) const noexcept;
    [[nodiscard]] bool entity_render_resident(EntityId entity) const noexcept;
    [[nodiscard]] bool entity_active(EntityId entity) const noexcept;
    void index_character_colliders();
    [[nodiscard]] bool belongs_to_character(const Collider& collider, EntityId body, EntityId actor) const noexcept;

    std::unordered_map<EntityId, Transform> transforms;
    std::unordered_map<EntityId, Renderable> renderables;
    std::unordered_map<EntityId, std::shared_ptr<MaterialAnimation>> material_animations;
    std::unordered_set<EntityId> layered_renderables;
    [[nodiscard]] bool has_animated_materials() const noexcept;

    std::unordered_map<EntityId, GroundSurface> ground_surfaces;
    std::vector<FxParticle> fx_particles;
    std::vector<FxTrace> fx_traces;
    FxStats fx_stats;
    std::shared_ptr<const ScientificVolume> scientific_volume;
    std::shared_ptr<const LiveVolumeFrame> live_volume;
    // Publish on the simulation thread between frames. Planes are x-fastest.
    void set_live_volume(std::span<const float> density, std::span<const float> heat);
    void restore_baked_volume() noexcept { live_volume.reset(); }
    bool materials_sample_volume{};
    std::deque<GroundTrack> ground_tracks;
    std::uint64_t ground_track_sequence{};
    [[nodiscard]] const GroundSurface& ground_response(EntityId entity) const;
    void refresh_ground_tracks(double seconds);
    void stamp_track(GroundTrack track);
    void record_wheel_track(EntityId actor, VehicleWheel& wheel, double dt);
    [[nodiscard]] WorldVector3 ground_local_point(EntityId receiver, WorldVector3 point) const;
    [[nodiscard]] WorldVector3 ground_world_point(EntityId receiver, WorldVector3 point) const;
    std::unordered_map<EntityId, RigidBody> rigid_bodies;
    std::unordered_map<EntityId, VehicleRig> vehicle_rigs;
    std::unordered_map<EntityId, Collider> colliders;
    std::unordered_map<EntityId,std::vector<WaterRipple>> water_ripples;
    void validate_water_surface(EntityId id) const;
    void apply_water_ripples(EntityId id, double seconds, CookedCollisionAsset& mesh) const;
    FractureState fractures;
    std::unordered_map<std::string, PhysicsJoint> physics_joints;
    std::unordered_map<EntityId, ParticlePhysics> particles;
    std::unordered_map<EntityId, Camera> cameras;
    std::unordered_map<EntityId, DirectionalLight> lights;
    std::unordered_map<EntityId, EntityAttachment> attachments;
    std::unordered_map<EntityId, GroomSimulation> groom_simulations;
    std::unordered_map<EntityId, ReflectionProbe> reflection_probes;
    std::unordered_map<EntityId, std::string> roles;
    std::unordered_map<std::string, AssetRecord> assets;
    std::unordered_map<std::string, Skeleton> skeletons;
    std::unordered_map<std::string, AnimationClip> animation_clips;
    std::unordered_map<std::string, SkinBinding> skin_bindings;
    std::vector<MorphTarget> morph_targets;
    std::vector<FacialControl> facial_controls;
    std::unordered_map<std::string, FacialPose> facial_poses;
    [[nodiscard]] double morph_weight(const std::string& skeleton_id, std::size_t index) const;
    std::vector<FacialJointDriver> facial_joint_drivers;
    std::vector<OralCavityProfile> oral_cavity_profiles;
    std::vector<PhysicalAnimationBinding> physical_animation_bindings;
    std::vector<GraphInstruction> begin_play;
    std::vector<GraphInstruction> on_interact;
    std::vector<GraphInstruction> tick;
    std::unordered_map<std::string, double> variables;
    std::vector<std::string> events;
    std::string hud_text{"TC Runtime"};
    EntityId hud_focus{};  // Optional visual locator. No physics or input ownership.
    struct UiWidget {
        std::string id, type, text, accessible_name, on_activate;
        float x{}, y{}, width{}, height{};
        std::string image_asset_id;
        bool focused{false};
        std::string parent_id;
        float anchor_x{}, anchor_y{}, pivot_x{}, pivot_y{};
        float offset_x{}, offset_y{}, layout_width{}, layout_height{};
        float min_viewport_width{};
        bool responsive_layout{false};
        std::string binding, binding_prefix, binding_suffix, secondary_binding, binding_separator;
        std::string binding_value_format{"number"};
        int binding_precision{};
    };
    std::vector<UiWidget> ui_widgets;
    float ui_canvas_width{1920.0F}, ui_canvas_height{1080.0F};
    float ui_safe_left{}, ui_safe_top{}, ui_safe_right{}, ui_safe_bottom{};
    std::unordered_map<std::string, int> input_bindings{{"move_right", 'D'}, {"move_left", 'A'},
        {"move_forward", 'W'}, {"move_backward", 'S'}, {"jump", 32},
        {"crouch", 'C'}, {"crawl", 'V'}, {"walk", 17}, {"sprint", 16}, {"melee", 'F'},
        {"reload", 'R'}, {"flashlight", 'F'}, {"interact", 'E'}, {"dodge", 18},
        {"dash", 16}, {"drop_through", 'S'}, {"guard", 16}, {"handbrake", 32}, {"headlights", 'L'},
        {"reset_vehicle", 8}};
    GamepadBindings gamepad_bindings{};
    std::string scene_id;
    std::string save_slot{"autosave"};
    RenderSettings render_settings;
    double environment_seconds{0.0};
    double accumulated_snow{0.0};
    void advance_environment(double elapsed);
    // Refresh a visible wave at the environment clock, without ticking gameplay.
    bool sample_preview_wave(EntityId entity);
    SimulationSettings simulation_settings;
    NavigationSettings navigation_settings;
    std::unordered_set<EntityId> navigation_obstacles;
    std::vector<NavigationArea> navigation_areas;
    std::vector<NavigationLink> navigation_links;
    std::unordered_map<EntityId, NavigationAgentProfile> navigation_agents;
    std::unordered_map<std::string, BehaviorTree> behavior_trees;
    std::unordered_map<std::string, EnvironmentQuery> environment_queries;
    StreamingSettings streaming_settings{};
    double streaming_loading_range{100.0};
    struct StreamingSourceBinding {
        EntityId entity{0U};
        double loading_range{100.0};
        int priority{0};
    };
    std::vector<StreamingSourceBinding> streaming_sources;
    std::vector<StreamingCell> streaming_cells;
    std::unordered_map<EntityId, std::string> streaming_cell_by_entity;
    std::unordered_map<EntityId, std::string> streaming_hlod_cell_by_entity;
    std::unordered_map<std::string, bool> streaming_cell_residency;
    std::unordered_map<std::string, bool> streaming_cell_activation;
    std::unordered_map<std::string, bool> streaming_cell_layers_loaded;
    std::unordered_map<std::string, StreamingDataLayerState> streaming_data_layers;

private:
    EntityId next_entity_{1};
    std::vector<EntityId> entities_;
    std::unordered_map<EntityId, std::string> names_;
    std::unordered_map<std::string, EntityId> ids_by_name_;
};

struct UiRect { float x{}, y{}, width{}, height{}; bool visible{true}; };
std::vector<UiRect> layout_ui_widgets(const World& world, float viewport_width, float viewport_height,
                                      float ui_scale = 1.0F);

struct FootContactDiagnostic {
    std::string side;
    std::size_t sole_vertices{0};
    WorldVector3 sole_center{};
    double minimum_gap{0}, maximum_gap{0};
    bool planted{false};
    double correction{0};
    double reach_limit{0}, pelvis_drop{0}, maximum_vertex_speed{0}, maximum_penetration{0};
    EntityId actor_id{0}, support_id{0};
    std::uint64_t plant_serial{0};
    bool support_static{false};
    std::optional<WorldVector3> support_local_center;
    bool support_deforming{};
    std::optional<double> support_deformation_y;
};

class Runtime {
public:
    Runtime();
    ~Runtime();
    Runtime(const Runtime&) = delete;
    Runtime& operator=(const Runtime&) = delete;
    bool load_manifest(const std::filesystem::path& path, std::string& error);
    void begin_play();
    // Zero initializes attached effects. Positive steps advance only their simulation.
    void preview_effects(double dt);
    [[nodiscard]] const std::vector<FootContactDiagnostic>& foot_contacts() const noexcept { return foot_contacts_; }
    void set_input_axis(float x, float y) noexcept;
    void set_jump_pressed(bool pressed) noexcept;
    void set_stance_pressed(bool crouch, bool crawl) noexcept;
    void set_gait_pressed(bool walk, bool sprint) noexcept;
    void set_melee_pressed(bool pressed) noexcept;
    void set_fighting_actions(bool attack, bool guard, bool throw_action) noexcept;
    void set_fighting_opponent_controls(float move_x, bool jump, bool attack, bool guard,
                                        bool throw_action, bool active = true) noexcept;
    void set_vehicle_controls(float throttle, float brake, float steering) noexcept;
    void set_vehicle_actions(bool handbrake, bool headlights, bool reset) noexcept;
    void set_xr_actions(bool teleport, bool grab) noexcept;
    void set_ar_actions(bool place, bool reset) noexcept;
    void set_combat_actions(bool primary, bool reload, bool aim = false) noexcept;
    void set_combat_weapon_switch(int direction) noexcept;
    // Uses the same graph operation path as authored gameplay so tools, tests,
    // and packaged players cannot diverge in morph, joint, or material response.
    // Actor overloads select an animated character by name. Omitting the target
    // edits the primary character, or the unbound preview if no character exists.
    bool set_facial_control(const std::string& rig_id, const std::string& control_id,
                            double value, std::string& error);
    bool set_facial_control(const std::string& rig_id, const std::string& control_id,
                            double value, std::string& error, const std::string& actor);
    bool look_at_facial_target(
        const std::string& rig_id, const WorldVector3& left_eye,
        const WorldVector3& right_eye, const WorldVector3& target,
        double maximum_yaw, double maximum_pitch, std::string& error, const std::string& actor);
    bool look_at_facial_target(
        const std::string& rig_id, const WorldVector3& left_eye,
        const WorldVector3& right_eye, const WorldVector3& target,
        double maximum_yaw, double maximum_pitch, std::string& error);
    void set_aim_axis(float x, float y) noexcept;
    void set_interaction_actions(bool flashlight, bool interact) noexcept;
    void set_combat_mobility_actions(bool target_lock, bool dodge) noexcept;
    void set_platforming_actions(bool dash, bool drop_through = false) noexcept;
    void set_strategy_actions(bool secondary, float zoom_delta = 0.0F) noexcept;
    void set_strategy_control_group(int group, bool assign) noexcept;
    void set_camera_orbit(float yaw_degrees, float pitch_degrees) noexcept;
    bool set_data_layer_state(const std::string& id, StreamingDataLayerState state);
    void configure_job_system(std::size_t worker_count, std::size_t queue_capacity = 1024);
    void set_success_trace_enabled(bool enabled) noexcept { success_trace_enabled_ = enabled; }
    void tick(float delta_seconds);
    bool save(const std::filesystem::path& path, std::string& error) const;
    bool load_save(const std::filesystem::path& path, std::string& error);

    [[nodiscard]] World& world() noexcept;
    [[nodiscard]] const World& world() const noexcept;
    [[nodiscard]] const RuntimeProfile& profile() const noexcept;
    [[nodiscard]] const std::vector<std::string>& debug_trace() const noexcept;
    [[nodiscard]] std::size_t debug_trace_start_index() const noexcept { return debug_trace_start_index_; }
    [[nodiscard]] const std::vector<PhysicsContact>& physics_contacts() const noexcept;
    [[nodiscard]] const std::vector<WaterContact>& water_contacts() const noexcept { return water_contacts_; }
    [[nodiscard]] const std::vector<PhysicsJointDiagnostic>& physics_joint_diagnostics() const noexcept;
    [[nodiscard]] const CrowdNavigation* crowd_navigation(EntityId actor) const noexcept;
    [[nodiscard]] bool navigation_point_blocked(EntityId actor, const WorldVector3& point) const;
    [[nodiscard]] bool project_navigation_point(
        EntityId actor, const WorldVector3& point, double search_radius,
        WorldVector3& projected_point) const;
    struct Playback {
        EntityId actor_id{};
        std::string clip, skeleton_id;
        double time_seconds{}, playback_speed{};
        bool playing{};
        std::vector<std::string> markers;
        bool terrain_controller{}, grounded{}, soles_fitted{};
    };
    [[nodiscard]] std::vector<Playback> character_playback() const;
    [[nodiscard]] double locomotion_heading_degrees() const noexcept { return primary_motion().locomotion_heading_degrees_; }
    [[nodiscard]] const std::string& directional_blend_animation_id() const noexcept { return primary_motion().directional_blend_animation_id_; }
    [[nodiscard]] double directional_blend_weight() const noexcept { return primary_motion().directional_blend_weight_; }
    [[nodiscard]] double animation_time_seconds() const noexcept { return primary_motion().animation_time_seconds_; }
    [[nodiscard]] double animation_playback_speed() const noexcept { return primary_motion().animation_playback_speed_; }
    [[nodiscard]] const std::string& active_animation_id() const noexcept { return primary_motion().active_animation_id_; }
    [[nodiscard]] const std::string& previous_animation_id() const noexcept { return primary_motion().previous_animation_id_; }
    [[nodiscard]] std::uint64_t motion_match_searches() const noexcept { return motion_match_searches_; }
    [[nodiscard]] double animation_blend_alpha() const noexcept {
        const auto& motion = primary_motion();
        return motion.previous_animation_id_.empty() || motion.animation_blend_duration_seconds_ <= 0.0 ? 1.0 :
            std::clamp(motion.animation_blend_elapsed_seconds_ / motion.animation_blend_duration_seconds_, 0.0, 1.0);
    }
    [[nodiscard]] bool raycast(const WorldVector3& origin, const WorldVector3& direction,
                               double maximum_distance, PhysicsRayHit& hit,
                               std::uint32_t layer_mask = 0xFFFFFFFFU,
                               EntityId ignored_entity = 0U,
                               bool ignore_triggers = false) const;
    [[nodiscard]] bool sweep_capsule(
        const WorldVector3& start, const WorldVector3& delta,
        double radius, double half_height, PhysicsSweepHit& hit,
        std::uint32_t layer_mask = 0xFFFFFFFFU,
        EntityId ignored_entity = 0U, bool ignore_triggers = true) const;
    [[nodiscard]] std::vector<EntityId> overlap_capsule(
        const WorldVector3& position, double radius, double half_height,
        std::uint32_t layer_mask = 0xFFFFFFFFU,
        EntityId ignored_entity = 0U, bool ignore_triggers = true) const;
    [[nodiscard]] CharacterMoveResult move_capsule(
        const WorldVector3& start, const WorldVector3& desired_delta,
        double radius, double half_height, double skin_width = 0.01,
        int maximum_iterations = 4, std::uint32_t layer_mask = 0xFFFFFFFFU,
        EntityId ignored_entity = 0U) const;
    bool enter_ragdoll(const std::string& skeleton_id, EntityId character_root,
                       double blend_seconds = 0.15, double muscle_strength = 0.0);
    bool recover_ragdoll(const std::string& skeleton_id,
                         double recovery_seconds = 0.35, double get_up_seconds = 0.45,
                         std::string face_up_clip = {}, std::string face_down_clip = {});
    [[nodiscard]] const RagdollDiagnostic* ragdoll_diagnostic(
        const std::string& skeleton_id) const noexcept;
    [[nodiscard]] const RagdollDiagnostic* ragdoll_diagnostic(
        const std::string& skeleton_id, EntityId actor) const noexcept;
    // Actual skinned pelvis height above support, relative to standing bind height.
    [[nodiscard]] std::optional<double> stand_up_height_ratio(const RagdollDiagnostic& body) const;
    bool recover_ragdoll(EntityId actor, const std::string& skeleton_id,
                         double recovery_seconds = 0.35, double get_up_seconds = 0.45,
                         std::string face_up_clip = {}, std::string face_down_clip = {});

private:
    [[nodiscard]] const std::string* physics_pose_id(
        const std::string& skeleton_id, EntityId actor) const noexcept;
    struct MotionFrame {
        std::string clip_id;
        std::string family;
        std::size_t frame{0};
        double velocity_x{0.0};
        double velocity_z{0.0};
        double pelvis_height{0.0};
        std::array<WorldVector3, 4> joints{};
    };
    struct MotionIntent {
        double velocity_x{0.0};
        double velocity_z{0.0};
        double acceleration{0.0};
    };
    struct ProjectileState {
        EntityId owner{0U};
        EntityId target{0U};
        double damage{0.0};
        double remaining_seconds{0.0};
    };
    struct CombatWeaponSlot {
        std::string id;
        int magazine_capacity{1};
        int reserve_capacity{0};
        double damage_override{0.0};
        double projectile_speed_override{0.0};
        double cooldown_override{0.0};
        bool unlocked{true};
    };
    enum class NavigationMoveResult { moving, arrived, failed };
    NavigationMoveResult navigate_actor_to_position(
        EntityId actor, const WorldVector3& destination, double speed,
        double stop_distance, double repath_distance, float delta_seconds,
        const std::string& destination_label);
    NavigationMoveResult patrol_actor(
        EntityId actor, const std::vector<WorldVector3>& points, double speed,
        double arrival_tolerance, double repath_distance, double wait_seconds,
        bool loop, float delta_seconds);
    struct EnvironmentQueryResult {
        bool found{false};
        WorldVector3 point{};
        double score{0.0};
        std::size_t candidates{0U};
        std::size_t passing{0U};
    };
    [[nodiscard]] EnvironmentQueryResult evaluate_environment_query(
        const EnvironmentQuery& query);
    void execute(const std::vector<GraphInstruction>& instructions, float delta_seconds);
    struct SpatialTarget {
        EntityId id{};
        double radius{}, points{};
        std::string activation, effect;
        bool collected{}, nearby{};
        std::unordered_map<EntityId, Renderable>::node_type hidden;
    };
    struct SpatialMatch {
        EntityId player{};
        bool active{};
        std::vector<std::string> arguments;
        std::vector<SpatialTarget> targets;
        WorldVector3 start{};
        std::vector<std::pair<double, std::size_t>> contacts;
        bool manual_exit{}, touch_exit{};
        double half_width{}, half_length{}, duration{}, goal{};
        std::string timeout, restart, on_goal;
    };
    SpatialMatch spatial_match_;
    void prepare_spatial_match(const GraphInstruction& instruction);
    void update_spatial_match(double delta_seconds);
    void simulate(double delta_seconds);
    void simulate_step(double step_seconds);
    void update_vehicle_wheels(double step);
    void record_foot_plant(EntityId actor, EntityId support, bool left, WorldVector3 center,
                           WorldVector3 normal, WorldVector3 forward, double width, double length);
    [[nodiscard]] bool raycast_surface(const WorldVector3& origin, const WorldVector3& direction,
                                      double maximum_distance, PhysicsRayHit& hit, std::uint32_t layer_mask,
                                      EntityId ignored_entity, bool ignore_triggers, bool static_only) const;
    void update_trigger_overlaps();
    void solve_physics_joints(double step_seconds);
    void simulate_microscopic_forces(double step_seconds, bool molecular);
    void simulate_fluid_forces(double step_seconds);
    void apply_water_forces(EntityId id, RigidBody& body, const Transform& pose,
                            const Collider& shape, const std::array<WorldVector3,3>& basis,
                            double step);
    void emit_water_wakes();
    void apply_thermal_motion(double step_seconds);
    [[nodiscard]] double distance_along_ground(EntityId id, double x, double z) const;
    void apply_facial_joint_drives();
    bool execute_face_command(const std::string& operation,std::vector<std::string> arguments,
                              const std::string& actor,std::string& error);
    void apply_physical_animation_drives(double step_seconds);
    void blend_physical_animation_pose();
    void update_ragdoll_lifecycle(double step_seconds);
    void update_world_streaming(double delta_seconds);
    void spawn_surface_mark(const WorldVector3& point, const WorldVector3& normal,
                            const TcGraphVector3& color, double size,
                            double lifetime_seconds, std::size_t maximum_marks);
    void publish_damage_stimulus(EntityId attacker, EntityId target, double damage,
                                 const WorldVector3& hit_point);
    std::size_t restore_combat_body_zones(EntityId target, const std::string& target_name);
    [[nodiscard]] bool ragdoll_locks_character(EntityId entity) const noexcept;

    // Actor-relative targets are resolved once per fall in metres. Artists'
    // clips take precedence and never allocate procedural recovery data.
    struct StandUpPose {
        std::size_t pelvis{};
        Skeleton::LegChains legs{};
        std::optional<Skeleton::LegChains> arms;
        std::array<Matrix4, 2> feet{};
        std::array<double, 2> foot_ground{}, clearance{};
        std::array<Matrix4, 2> foot_bind{};
        struct Support {
            EntityId id{};
            Matrix4 frame{};
            WorldVector3 point{};
        };
        std::array<Support, 2> anchors{};
        Support base{};
        std::vector<Matrix4> fallen;
        std::array<WorldVector3, 4> limb_target{};
        std::array<WorldVector3, 4> bend_target{};
        double minimum_normal{0.7};
        std::optional<std::size_t> head;
        WorldVector3 forward{}, center{};
        double height{}, ground{};
        std::unordered_map<std::size_t, std::vector<std::size_t>> descendants;
    };
    struct RagdollState {
        RagdollDiagnostic diagnostic;
        double elapsed{0.0};
        double enter_seconds{0.15};
        double recovery_seconds{0.35};
        double get_up_seconds{0.45};
        double ragdoll_muscle_strength{0.0};
        double recovery_start_blend{1.0};
        double recovery_start_strength{0.0};
        WorldVector3 recovery_start{};
        double recovery_start_yaw{0.0};
        double recovery_target_yaw{0.0};
        std::string face_up_clip;
        std::string face_down_clip;
        std::optional<StandUpPose> stand_up;
    };
    void prepare_stand_up(RagdollState& state, const Skeleton& skeleton, const Transform& body,
                          std::size_t primary_joint);
    void pose_stand_up(Skeleton& skeleton, const StandUpPose& plan, const Transform& actor,
                       bool face_up, double progress);
    void update_stand_up_support(RagdollState& state);
    void apply_stand_up_poses();
    void support_recovering_limbs();

    struct TerrainCharacter {
        double step_height{0.25}, snap_distance{0.25}, maximum_slope{45.0};
        bool grounded{false};
        double stride_scale{1.0}, terrain_seconds{0.0}, terrain_stride_target{0.6};
        WorldVector3 ground_normal{0,1,0};
        EntityId support{};
        Matrix4 support_frame{};
    };
    struct SoleVertex {
        struct Influence { std::size_t joint; WorldVector3 local; double weight; };
        std::vector<Influence> influences;
    };
    struct SoleGeometry {
        std::array<std::vector<SoleVertex>,2> soles;
        std::string skeleton_id;
        std::array<std::array<std::size_t,3>,2> chains{};
        std::array<Matrix4,2> ankle_rest_basis{};
        std::array<double,2> ankle_clearance{};
        std::size_t pelvis{};
        std::unordered_map<std::size_t, std::vector<std::size_t>> affected_joints;
        bool initialized{false};
    };
    // Immutable per-fit skin samples. Share the fit, never the live skeleton or its contacts.
    struct FallContacts {
        struct Patch { std::uint32_t end; };
        struct Span {
            std::size_t joint;
            WorldVector3 low, high;
        };
        struct Cluster {
            std::vector<Span> bounds;
            std::vector<Patch> patches;
            std::vector<SoleVertex::Influence> influences;
            std::uint8_t limb{};
            unsigned dependencies{};
        };
        std::vector<Cluster> clusters;
        std::vector<std::uint8_t> limbs;
        std::array<std::size_t, 4> pivots{};
        double height{};
    };
    void support_fallen_skin();
    struct FootPlacementState : SoleGeometry {
        std::array<ContactTrail, 2> trails{};
        std::array<Matrix4,2> support_frames{};
        std::array<EntityId,2> supports{};
        std::array<std::uint64_t,2> plant_serial{}, printed_plant_serial{};
        double sole_lift{0};
        WorldVector3 previous_actor_position{};
        std::array<WorldVector3,2> previous_authored_centers{};
        std::array<WorldVector3,2> anchors{}, plant_normals{};
        std::array<double,2> plant_yaws{};
        std::array<bool,2> orientation_initialized{}, previous_planted{};
        std::array<std::vector<WorldVector3>,2> previous_sole_points;

        std::array<bool,2> locked{}, released{};
        std::array<WorldVector3,2> release_anchors{};
        std::array<double,2> release_age{1.0,1.0};
        double pelvis_drop{0.0};
        double previous_root_y{0.0}, visual_root_offset{0.0};
        bool root_initialized{false}, pelvis_initialized{false};
        double previous_pelvis_y{0};
    };
    void support_terrain_character(EntityId entity, double seconds);
    [[nodiscard]] bool pass_through_platform(EntityId body, EntityId platform,
                                             double previous_foot, double top, double rise) const;
    [[nodiscard]] bool character_has_ground_support(EntityId entity, double probe_distance = 0.12, EntityId* support = nullptr) const;
    std::unordered_map<EntityId,TerrainCharacter> terrain_characters_;
    std::vector<FootContactDiagnostic> foot_contacts_;
    // Clip curves and sampled matrices stay shared. Each controller owns its
    // time, transitions, world-space contacts and writable pose.
    struct CharacterMotion {
        EntityId actor_id_{0};
        std::string rig_id_, skeleton_id_, idle_clip_;
        std::unordered_map<std::string, std::string> surface_sources_;
        WorldVector3 step_start_{};
        bool match_travel_{false};
        std::vector<std::string> markers_;
        FootPlacementState foot_placement_;
        std::shared_ptr<const FallContacts> fall_contacts_;
        EntityId locomotion_entity_{0};
        std::string locomotion_heading_joint_;
        std::string directional_blend_animation_id_;
        double directional_blend_weight_{0.0};
        std::string directional_blend_target_animation_id_;
        double directional_blend_target_weight_{0.0};
        double locomotion_heading_degrees_{0.0};
        double previous_locomotion_heading_degrees_{0.0};
        std::string active_animation_id_;
        std::string previous_animation_id_;
        double animation_time_seconds_{0.0};
        double morph_animation_time_seconds_{0.0};
        double previous_animation_time_seconds_{0.0};
        double animation_blend_duration_seconds_{0.0};
        double animation_blend_elapsed_seconds_{0.0};
        double animation_playback_speed_{1.0};
        bool animation_playing_{true};
    };
    // The legacy unaddressed graph channel is used by standalone clip previews.
    CharacterMotion preview_motion_;
    std::map<EntityId, CharacterMotion> character_motion_;
    EntityId primary_character_{0};
    [[nodiscard]] const CharacterMotion& primary_motion() const noexcept;
    CharacterMotion& motion_for_actor(EntityId actor, const std::string& clip);
    CharacterMotion& playback_target(const std::vector<std::string>& args, std::size_t actor_slot,
                                     const std::string& clip);
    void prepare_character_motion();
    void reset_facial_pose(const CharacterMotion& motion);
    FacialPose* actor_face(const std::string& actor);
    void apply_facial_materials(const std::string& rig_id, const FacialPose* pose,
                                const std::unordered_map<std::string,double>& controls);
    void prepare_foot_contacts(CharacterMotion& motion);
    void prepare_fall_contacts(CharacterMotion& motion);
    void prepare_terrain_controllers();
    void release_missing_characters();
    void evaluate_animation(CharacterMotion& motion, double delta_seconds);
    void place_locomotion_feet(double seconds, CharacterMotion& motion);
    [[nodiscard]] double blended_gait_speed(const CharacterMotion& motion, const AnimationClip& clip) const;
    FxRuntime fx_;
    std::unordered_map<std::size_t, FxEvent> impact_events_;
    struct SurfaceMark {
        EntityId entity{0U};
        double remaining_seconds{0.0};
    };
    struct DetachedBodyPart {
        EntityId entity{0U};
        double remaining_seconds{0.0};
    };
    std::vector<SurfaceMark> surface_marks_;
    std::vector<DetachedBodyPart> detached_body_parts_;
    std::unordered_map<EntityId, Renderable> combat_hidden_zone_renderables_;
    std::unordered_map<EntityId, EntityId> combat_hidden_zone_owners_;
    std::unordered_map<EntityId, std::string> combat_hidden_zone_ids_;
    std::unordered_map<EntityId, EntityId> combat_wound_caps_;
    std::unordered_map<std::string, std::size_t> presentation_event_cursors_;
    std::uint64_t event_log_pruned_total_{0U};
    std::uint64_t surface_mark_sequence_{0U};
    std::uint64_t detached_body_part_sequence_{0U};
    World world_;
    // Save compatibility uses authored membership even after gameplay removes an actor.
    std::filesystem::path scene_manifest_;
    std::unordered_set<std::string> scene_entities_;
    std::unordered_set<std::string> graph_spawn_names_;
    std::unique_ptr<JobSystem> job_system_;
    WorldStreamingRuntime streaming_runtime_;
    struct PendingStreamingLoad {
        std::future<void> future;
        std::shared_ptr<std::uint64_t> bytes;
        std::shared_ptr<std::atomic_bool> cancelled;
        std::uint64_t submitted_frame{0};
    };
    std::unordered_map<std::string, PendingStreamingLoad> streaming_load_jobs_;
    std::unordered_map<EntityId, WorldVector3> previous_streaming_sources_;
    RuntimeProfile profile_;
    std::vector<std::string> debug_trace_;
    std::size_t debug_trace_start_index_{0};
    bool success_trace_enabled_{true};
    TcGraphVector2 input_axis_{};
    float planar_input_x_{0.0F};
    TcGraphVector2 aim_axis_{0.0F, 1.0F};
    TcGraphVector2 cursor_axis_{0.0F, 1.0F};
    bool jump_pressed_{false};
    bool crouch_pressed_{false};
    bool crawl_pressed_{false};
    bool walk_pressed_{false};
    bool sprint_pressed_{false};
    bool melee_pressed_{false};
    bool melee_was_pressed_{false};
    bool fighting_attack_pressed_{false};
    bool fighting_attack_was_pressed_{false};
    bool fighting_guard_pressed_{false};
    bool fighting_throw_pressed_{false};
    bool fighting_throw_was_pressed_{false};
    float fighting_opponent_move_x_{0.0F};
    bool fighting_opponent_jump_pressed_{false};
    bool fighting_opponent_jump_was_pressed_{false};
    bool fighting_opponent_attack_pressed_{false};
    bool fighting_opponent_attack_was_pressed_{false};
    bool fighting_opponent_guard_pressed_{false};
    bool fighting_opponent_throw_pressed_{false};
    bool fighting_opponent_throw_was_pressed_{false};
    bool fighting_opponent_controls_active_{false};
    float vehicle_throttle_{0.0F};
    float vehicle_brake_{0.0F};
    float vehicle_steering_{0.0F};
    bool vehicle_controls_explicit_{false};
    bool vehicle_handbrake_pressed_{false};
    bool vehicle_headlights_pressed_{false};
    bool vehicle_headlights_was_pressed_{false};
    bool vehicle_reset_pressed_{false};
    bool vehicle_reset_was_pressed_{false};
    bool xr_teleport_pressed_{false};
    bool xr_teleport_was_pressed_{false};
    bool xr_grab_pressed_{false};
    bool xr_grab_was_pressed_{false};
    bool ar_place_pressed_{false};
    bool ar_place_was_pressed_{false};
    bool ar_reset_pressed_{false};
    bool ar_reset_was_pressed_{false};
    bool primary_action_pressed_{false};
    bool primary_action_was_pressed_{false};
    bool reload_pressed_{false};
    bool reload_was_pressed_{false};
    bool combat_aim_pressed_{false};
    bool flashlight_pressed_{false};
    bool flashlight_was_pressed_{false};
    bool interact_pressed_{false};
    bool interact_was_pressed_{false};
    bool sprint_allowed_{true};
    bool target_lock_pressed_{false};
    bool target_lock_was_pressed_{false};
    bool dodge_pressed_{false};
    bool dodge_was_pressed_{false};
    bool dash_pressed_{false};
    bool dash_was_pressed_{false};
    bool drop_through_pressed_{false};
    bool drop_through_was_pressed_{false};
    bool secondary_action_pressed_{false};
    bool secondary_action_was_pressed_{false};
    float strategy_zoom_delta_{0.0F};
    bool jump_was_pressed_{false};
    std::unordered_map<EntityId, double> character_ground_grace_seconds_;
    std::unordered_map<EntityId, double> character_jump_buffer_seconds_;
    std::unordered_map<EntityId, bool> character_was_grounded_;
    std::unordered_map<EntityId, double> character_land_seconds_;
    std::unordered_map<EntityId, double> character_landing_grace_seconds_;
    std::unordered_map<EntityId, double> character_jump_start_seconds_;
    std::unordered_map<EntityId, double> character_melee_seconds_;
    std::unordered_map<EntityId, double> character_locomotion_grace_seconds_;
    std::unordered_map<EntityId, bool> character_locomotion_moving_;
    std::unordered_map<EntityId, std::pair<double, double>> character_standing_capsules_;
    std::unordered_map<EntityId, WorldVector3> character_standing_capsule_offsets_;
    std::unordered_map<EntityId, int> character_effective_stance_;
    std::unordered_map<EntityId, double> character_base_yaw_degrees_;
    std::unordered_map<EntityId, std::array<double, 4>> vehicle_suspension_lengths_;
    std::unordered_map<EntityId, EntityId> xr_grabbed_entities_;
    std::unordered_map<EntityId, double> combat_fire_cooldown_seconds_;
    std::unordered_map<EntityId, double> combat_melee_sweep_cooldown_seconds_;
    std::unordered_map<EntityId, double> combat_hit_reaction_cooldown_seconds_;
    std::unordered_map<EntityId, double> combat_hit_reaction_sequence_;
    std::unordered_map<EntityId, int> combat_magazine_ammo_;
    std::unordered_map<EntityId, int> combat_reserve_ammo_;
    std::unordered_map<EntityId, int> combat_reserve_capacity_;
    std::unordered_map<EntityId, double> combat_reload_seconds_;
    std::unordered_map<EntityId, double> combat_reload_duration_seconds_;
    std::unordered_set<EntityId> combat_managed_weapons_;
    std::unordered_map<EntityId, double> combat_spread_degrees_;
    std::unordered_map<EntityId, std::uint64_t> combat_shot_sequences_;
    std::unordered_map<EntityId, bool> combat_was_aiming_;
    std::unordered_map<EntityId, std::vector<CombatWeaponSlot>> combat_weapon_slots_;
    std::unordered_map<EntityId, std::vector<int>> combat_weapon_magazines_;
    std::unordered_map<EntityId, std::vector<int>> combat_weapon_reserves_;
    std::unordered_map<EntityId, std::size_t> combat_active_weapon_indices_;
    std::unordered_set<std::string> combat_processed_hit_ids_;
    std::unordered_map<EntityId, std::unordered_map<std::string, double>> combat_zone_damage_;
    std::unordered_map<EntityId, std::unordered_set<std::string>> combat_severed_zones_;
    int combat_weapon_switch_direction_{0};
    std::unordered_map<EntityId, ProjectileState> combat_projectiles_;
    std::uint64_t combat_projectile_sequence_{0};
    std::unordered_map<EntityId, std::unordered_map<std::string, int>> gameplay_item_counts_;
    std::unordered_map<EntityId, std::unordered_map<std::string, int>> gameplay_item_kind_counts_;
    std::unordered_map<EntityId, std::string> gameplay_equipped_items_;
    std::unordered_map<EntityId, std::string> gameplay_equipped_item_kinds_;
    std::unordered_map<EntityId, std::vector<std::string>> gameplay_quick_item_order_;
    std::unordered_map<EntityId, std::unordered_map<std::string, std::string>> gameplay_item_kinds_;
    std::unordered_map<EntityId, std::size_t> gameplay_active_quick_item_indices_;
    std::unordered_map<EntityId, double> gameplay_item_action_cooldowns_;
    std::unordered_map<EntityId, ProjectileState> gameplay_throwables_;
    std::unordered_map<std::string, double> enemy_respawn_elapsed_seconds_;
    std::unordered_map<std::string, Renderable> enemy_spawn_appearance_;
    std::unordered_map<EntityId, double> arena_match_elapsed_seconds_;
    std::unordered_map<EntityId, double> arena_match_restart_elapsed_seconds_;
    std::unordered_map<EntityId, bool> arena_match_over_;
    std::unordered_map<EntityId, bool> player_respawn_dead_;
    std::unordered_map<EntityId, double> player_respawn_elapsed_seconds_;
    std::unordered_map<EntityId, double> player_respawn_invulnerability_seconds_;
    std::unordered_map<EntityId, bool> survival_stamina_exhausted_;
    std::unordered_map<EntityId, WorldVector3> automatic_door_closed_positions_;
    std::unordered_map<EntityId, EntityId> combat_locked_targets_;
    std::unordered_map<EntityId, int> combat_combo_counts_;
    std::unordered_map<EntityId, double> combat_combo_seconds_;
    std::unordered_map<EntityId, double> combat_dodge_cooldowns_;
    std::unordered_map<EntityId, double> combat_ai_attack_cooldowns_;
    std::unordered_map<EntityId, double> combat_ai_ranged_cooldowns_;
    std::unordered_map<std::string, double> ai_perception_memory_seconds_;
    std::unordered_map<std::string, bool> ai_perception_known_;
    std::unordered_map<EntityId, double> ai_damage_memory_seconds_;
    std::unordered_map<EntityId, double> ai_last_damage_stimulus_sequence_;
    std::unordered_map<EntityId, EntityId> ai_damage_sources_;
    std::unordered_map<EntityId, WorldVector3> fighting_start_positions_;
    std::unordered_map<EntityId, double> fighting_attack_cooldowns_;
    std::unordered_map<EntityId, double> fighting_hitstun_seconds_;
    std::unordered_map<EntityId, double> fighting_hitstop_seconds_;
    std::unordered_map<EntityId, double> platform_dash_cooldowns_;
    std::unordered_map<EntityId, double> platform_wall_jump_cooldowns_;
    std::unordered_map<EntityId, double> platform_drop_through_seconds_;
    std::unordered_map<EntityId, std::uint32_t> platform_original_collision_masks_;
    std::unordered_map<EntityId, WorldVector3> navigation_destinations_;
    std::unordered_map<EntityId, std::vector<NavigationWaypoint>> navigation_paths_;
    std::unordered_map<EntityId, NavigationGridCache> navigation_grid_caches_;
    struct CrowdRoute {
        CrowdNavigation status;
        WorldVector3 planned_goal{};
        std::uint64_t grid_revision{};
        std::vector<NavigationWaypoint> path;
        std::size_t waypoint{};
        double speed{}, stop{}, repath{};
        double maximum_slope{45.0}, step_height{0.25};
        std::size_t parked_count{};
        bool requested{};
        std::string walk_clip;
        std::vector<DeckCrossing> crossings;
        std::size_t crossing{};
        EntityId destination_floor{};
        bool crossing_now{};
        Transform last_support{};
        bool attached{};
        bool has_goal{};
        // Preserve the first narrow span until the walker leaves it. A
        // local sidestep must not change who has the right of way.
        WorldVector3 entrance{}, exit{};
        std::size_t surveyed_plan{};
        bool single_file{}, yielded{};
    };
    std::vector<EntityId> shuttles_;
    std::unordered_map<EntityId, Transform> initial_decks_;
    std::map<EntityId, CrowdRoute> crowd_routes_;
    std::map<double, NavigationGridCache> crowd_grids_;
    WalkSurfaceIndex terrain_meshes_, crowd_surfaces_;
    bool terrain_meshes_changed_{}, terrain_mesh_motion_{};
    void refresh_terrain_meshes();
    std::vector<std::array<double, 16>> crowd_floor_geometry_;
    bool collect_crowd_goals_{};
    void advance_crowd(double dt);
    std::unordered_map<EntityId, std::size_t> ai_patrol_indices_;
    std::unordered_map<EntityId, double> ai_patrol_wait_seconds_;
    std::unordered_map<EntityId, WorldVector3> ai_investigation_goals_;
    std::unordered_map<std::string, double> ai_behavior_actions_;
    std::unordered_map<std::string, EnvironmentQueryResult> ai_environment_query_results_;
    std::unordered_map<EntityId, double> strategy_camera_heights_;
    std::set<EntityId> strategy_selected_units_;
    std::unordered_map<EntityId, WorldVector3> strategy_selection_anchors_;
    std::array<std::set<EntityId>, 10> strategy_control_groups_{};
    int strategy_control_group_pressed_{0};
    bool strategy_control_group_assign_{false};
    std::unordered_map<std::string, RagdollState> ragdoll_states_;
    std::vector<MotionFrame> motion_frames_;
    std::unordered_map<EntityId, MotionIntent> motion_intents_;
    std::unordered_map<EntityId, Transform> spawn_transforms_;
    std::set<std::pair<EntityId, EntityId>> trigger_overlaps_;
    std::unordered_map<std::string, std::vector<std::size_t>> motion_frame_indices_by_family_;
    std::unordered_map<std::string, std::vector<std::size_t>> motion_frame_index_by_clip_;
    std::uint64_t motion_match_searches_{0};
    double camera_orbit_yaw_degrees_{0.0};
    double camera_orbit_pitch_degrees_{0.0};
    std::size_t broadphase_pairs_{0};
    std::size_t collision_contacts_{0};
    std::size_t solver_islands_{0};
    std::vector<PhysicsContact> physics_contacts_;
    std::vector<WaterContact> water_contacts_;
    WalkSurfaceIndex water_surfaces_;
    bool water_active_{};
    std::vector<PhysicsJointDiagnostic> physics_joint_diagnostics_;
    std::uint64_t simulation_step_index_{0};

};

std::string stable_asset_id(const std::string& type, const std::string& canonical_path);
bool build_skin_matrix_palette(const World& world, const std::string& skin_id, std::vector<Matrix4>& palette, std::string& error);
bool build_skin_matrix_palette_from_values(const World& world, const std::string& skin_id,
                                           const std::vector<float>& inverse_bind_values,
                                           std::vector<Matrix4>& palette, std::string& error);

}  // namespace tc::runtime

#endif
