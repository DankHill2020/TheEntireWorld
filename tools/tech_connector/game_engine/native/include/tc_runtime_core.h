#ifndef TC_RUNTIME_CORE_H
#define TC_RUNTIME_CORE_H

#include "tc_graph_runtime.h"
#include "tc_gamepad_input.h"

#include <cstdint>
#include <array>
#include <filesystem>
#include <memory>
#include <string>
#include <unordered_map>
#include <utility>
#include <vector>

namespace tc::runtime {

using EntityId = std::uint32_t;

// Normalize save paths for Win32 file APIs, including temporary and backup
// sidecars that may extend beyond MAX_PATH. Other platforms retain the path.
std::filesystem::path save_io_path(const std::filesystem::path& path);

struct WorldVector3 {
    double x{0.0};
    double y{0.0};
    double z{0.0};
};

struct Transform {
    WorldVector3 position{};
    TcGraphVector3 rotation{};
    TcGraphVector3 scale{1.0F, 1.0F, 1.0F};
};

struct Renderable {
    std::string mesh_asset;
    std::string material_asset;
    std::string base_color_texture;
    std::string normal_texture;
    std::string roughness_texture;
    std::string metallic_texture;
    std::string emission_texture;
    std::string skin_binding;
    TcGraphVector3 base_color{0.18F, 0.62F, 0.82F};
    float metallic{0.0F};
    float roughness{0.45F};
    bool casts_shadow{true};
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
};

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

struct DirectionalLight {
    TcGraphVector3 direction{-0.4F, -1.0F, -0.25F};
    TcGraphVector3 color{1.0F, 0.95F, 0.85F};
    float intensity{4.0F};
    bool casts_shadow{true};
    float angular_radius_degrees{0.266F};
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
};

struct GraphInstruction {
    std::string node_id;
    std::string operation;
    std::vector<std::string> arguments;
    std::string source_file;
    int source_line{0};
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
};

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
};

struct RuntimeProfile {
    double frame_ms{0.0};
    double foot_placement_ms{0.0};
    double graph_ms{0.0};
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

class World {
public:
    EntityId create_entity(std::string stable_name);
    bool destroy_entity(EntityId entity);
    [[nodiscard]] EntityId find_entity(const std::string& stable_name) const;
    [[nodiscard]] const std::vector<EntityId>& entities() const noexcept;
    [[nodiscard]] const std::string& name(EntityId entity) const;

    std::unordered_map<EntityId, Transform> transforms;
    std::unordered_map<EntityId, Renderable> renderables;
    std::unordered_map<EntityId, RigidBody> rigid_bodies;
    std::unordered_map<EntityId, Collider> colliders;
    std::unordered_map<std::string, PhysicsJoint> physics_joints;
    std::unordered_map<EntityId, ParticlePhysics> particles;
    std::unordered_map<EntityId, Camera> cameras;
    std::unordered_map<EntityId, DirectionalLight> lights;
    std::unordered_map<EntityId, ReflectionProbe> reflection_probes;
    std::unordered_map<std::string, AssetRecord> assets;
    std::unordered_map<std::string, Skeleton> skeletons;
    std::unordered_map<std::string, AnimationClip> animation_clips;
    std::unordered_map<std::string, SkinBinding> skin_bindings;
    std::vector<PhysicalAnimationBinding> physical_animation_bindings;
    std::vector<GraphInstruction> begin_play;
    std::vector<GraphInstruction> tick;
    std::unordered_map<std::string, double> variables;
    std::vector<std::string> events;
    std::string hud_text{"TC Runtime"};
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
    };
    std::vector<UiWidget> ui_widgets;
    float ui_canvas_width{1920.0F}, ui_canvas_height{1080.0F};
    float ui_safe_left{}, ui_safe_top{}, ui_safe_right{}, ui_safe_bottom{};
    std::unordered_map<std::string, int> input_bindings{{"move_right", 'D'}, {"move_left", 'A'},
        {"move_forward", 'W'}, {"move_backward", 'S'}, {"jump", 32},
        {"crouch", 'C'}, {"crawl", 'V'}};
    GamepadBindings gamepad_bindings{};
    std::string scene_id;
    std::string save_slot{"autosave"};
    RenderSettings render_settings;
    SimulationSettings simulation_settings;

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
};

class Runtime {
public:
    bool load_manifest(const std::filesystem::path& path, std::string& error);
    void begin_play();
    [[nodiscard]] const std::vector<FootContactDiagnostic>& foot_contacts() const noexcept { return foot_contacts_; }
    void set_input_axis(float x, float y) noexcept;
    void set_jump_pressed(bool pressed) noexcept;
    void set_stance_pressed(bool crouch, bool crawl) noexcept;
    void set_camera_orbit(float yaw_degrees, float pitch_degrees) noexcept;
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
    [[nodiscard]] const std::vector<PhysicsJointDiagnostic>& physics_joint_diagnostics() const noexcept;
    [[nodiscard]] double locomotion_heading_degrees() const noexcept { return locomotion_heading_degrees_; }
    [[nodiscard]] double animation_time_seconds() const noexcept { return animation_time_seconds_; }
    [[nodiscard]] double animation_playback_speed() const noexcept { return animation_playback_speed_; }
    [[nodiscard]] const std::string& active_animation_id() const noexcept { return active_animation_id_; }
    [[nodiscard]] const std::string& previous_animation_id() const noexcept { return previous_animation_id_; }
    [[nodiscard]] std::uint64_t motion_match_searches() const noexcept { return motion_match_searches_; }
    [[nodiscard]] double animation_blend_alpha() const noexcept {
        return previous_animation_id_.empty() || animation_blend_duration_seconds_ <= 0.0 ? 1.0 :
            std::clamp(animation_blend_elapsed_seconds_ / animation_blend_duration_seconds_, 0.0, 1.0);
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

private:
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
    void execute(const std::vector<GraphInstruction>& instructions, float delta_seconds);
    void simulate(double delta_seconds);
    void simulate_step(double step_seconds);
    void solve_physics_joints(double step_seconds);
    void simulate_microscopic_forces(double step_seconds, bool molecular);
    void simulate_fluid_forces(double step_seconds);
    void apply_thermal_motion(double step_seconds);
    void evaluate_animation(double delta_seconds);
    void apply_physical_animation_drives(double step_seconds);
    void blend_physical_animation_pose();
    void update_ragdoll_lifecycle(double step_seconds);
    [[nodiscard]] bool ragdoll_locks_character(EntityId entity) const noexcept;

    struct RagdollState {
        RagdollDiagnostic diagnostic;
        double elapsed{0.0};
        double enter_seconds{0.15};
        double recovery_seconds{0.35};
        double get_up_seconds{0.45};
        double ragdoll_muscle_strength{0.0};
        WorldVector3 recovery_start{};
        double recovery_start_yaw{0.0};
        double recovery_target_yaw{0.0};
        std::string face_up_clip;
        std::string face_down_clip;
    };

    struct TerrainCharacter {
        double step_height{0.25}, snap_distance{0.25}, maximum_slope{45.0};
        bool grounded{false};
        double stride_scale{1.0}, terrain_seconds{0.0}, terrain_stride_target{0.6};
        WorldVector3 ground_normal{0,1,0};
    };
    struct SoleVertex { WorldVector3 rest; std::vector<std::pair<std::size_t,double>> influences; };
    struct FootPlacementState {
        std::array<std::vector<SoleVertex>,2> soles;
        std::vector<float> inverse_bind;
        std::string skin_id;
        std::array<WorldVector3,2> anchors{}, plant_normals{};
        std::array<double,2> plant_yaws{};
        std::array<bool,2> orientation_initialized{}, previous_planted{};
        std::array<std::vector<WorldVector3>,2> previous_sole_points;

        std::array<bool,2> locked{}, released{};
        std::array<WorldVector3,2> release_anchors{};
        std::array<double,2> release_age{1.0,1.0};
        bool initialized{false};
        double pelvis_drop{0.0};
        double previous_root_y{0.0}, visual_root_offset{0.0};
        bool root_initialized{false}, pelvis_initialized{false};
        double previous_pelvis_y{0};
    };
    void support_terrain_character(EntityId entity, double seconds);
    void place_locomotion_feet(double seconds);
    std::unordered_map<EntityId,TerrainCharacter> terrain_characters_;
    FootPlacementState foot_placement_;
    std::vector<FootContactDiagnostic> foot_contacts_;
    EntityId locomotion_entity_{0};
    std::string locomotion_heading_joint_;
    double locomotion_heading_degrees_{0.0};
    double previous_locomotion_heading_degrees_{0.0};
    World world_;
    RuntimeProfile profile_;
    std::vector<std::string> debug_trace_;
    std::size_t debug_trace_start_index_{0};
    bool success_trace_enabled_{true};
    TcGraphVector2 input_axis_{};
    bool jump_pressed_{false};
    bool crouch_pressed_{false};
    bool crawl_pressed_{false};
    bool jump_was_pressed_{false};
    std::unordered_map<EntityId, double> character_ground_grace_seconds_;
    std::unordered_map<EntityId, double> character_jump_buffer_seconds_;
    std::unordered_map<EntityId, bool> character_was_grounded_;
    std::unordered_map<EntityId, double> character_land_seconds_;
    std::unordered_map<EntityId, double> character_landing_grace_seconds_;
    std::unordered_map<EntityId, double> character_jump_start_seconds_;
    std::unordered_map<EntityId, std::pair<double, double>> character_standing_capsules_;
    std::unordered_map<EntityId, WorldVector3> character_standing_capsule_offsets_;
    std::unordered_map<EntityId, int> character_effective_stance_;
    std::unordered_map<EntityId, double> character_base_yaw_degrees_;
    std::unordered_map<std::string, RagdollState> ragdoll_states_;
    std::vector<MotionFrame> motion_frames_;
    std::unordered_map<EntityId, MotionIntent> motion_intents_;
    std::unordered_map<std::string, std::vector<std::size_t>> motion_frame_indices_by_family_;
    std::unordered_map<std::string, std::vector<std::size_t>> motion_frame_index_by_clip_;
    std::uint64_t motion_match_searches_{0};
    double camera_orbit_yaw_degrees_{0.0};
    double camera_orbit_pitch_degrees_{0.0};
    std::size_t broadphase_pairs_{0};
    std::size_t collision_contacts_{0};
    std::size_t solver_islands_{0};
    std::vector<PhysicsContact> physics_contacts_;
    std::vector<PhysicsJointDiagnostic> physics_joint_diagnostics_;
    std::uint64_t simulation_step_index_{0};
    std::string active_animation_id_;
    std::string previous_animation_id_;
    double animation_time_seconds_{0.0};
    double previous_animation_time_seconds_{0.0};
    double animation_blend_duration_seconds_{0.0};
    double animation_blend_elapsed_seconds_{0.0};
    double animation_playback_speed_{1.0};
    bool animation_playing_{true};
};

std::string stable_asset_id(const std::string& type, const std::string& canonical_path);
bool build_skin_matrix_palette(const World& world, const std::string& skin_id, std::vector<Matrix4>& palette, std::string& error);
bool build_skin_matrix_palette_from_values(const World& world, const std::string& skin_id,
                                           const std::vector<float>& inverse_bind_values,
                                           std::vector<Matrix4>& palette, std::string& error);

}  // namespace tc::runtime

#endif
