#include "tc_runtime_core.h"

#include <algorithm>
#include <chrono>
#include <cctype>
#include <cmath>
#include <filesystem>
#include <iostream>
#include <string>

int main(int argc, char** argv) {
    if (argc != 2) {
        std::cerr << "usage: tc_facial_curve_runtime_tests <Content/main.tcruntime>\n";
        return 2;
    }

    if (tc::runtime::resolve_facial_lod_level(0.0) != 0
        || tc::runtime::resolve_facial_lod_level(4.0) != 0
        || tc::runtime::resolve_facial_lod_level(4.01) != 1
        || tc::runtime::resolve_facial_lod_level(10.01) != 2
        || tc::runtime::resolve_facial_lod_level(20.01) != 3
        || tc::runtime::resolve_facial_lod_level(100.0, false) != 0) {
        std::cerr << "facial LOD distance thresholds are not deterministic\n";
        return 23;
    }

    tc::runtime::Runtime runtime;
    std::string error;
    if (!runtime.load_manifest(std::filesystem::path(argv[1]), error)) {
        std::cerr << "manifest load failed: " << error << '\n';
        return 3;
    }

    std::size_t covered_facial_controls = 0;
    std::size_t joint_only_facial_controls = 0;
    for (const auto& control : runtime.world().facial_controls) {
        const bool has_live_shape = std::any_of(
            control.outputs.begin(), control.outputs.end(), [&](const auto& output) {
                return std::any_of(
                    runtime.world().morph_targets.begin(), runtime.world().morph_targets.end(),
                    [&](const auto& target) {
                        return target.deformer_id == control.deformer_id
                            && target.id == output.target_id;
                    });
            });
        const bool has_live_joint = std::any_of(
            runtime.world().facial_joint_drivers.begin(),
            runtime.world().facial_joint_drivers.end(), [&](const auto& driver) {
                if (driver.rig_id != control.rig_id || driver.control_id != control.id) return false;
                return std::any_of(
                    runtime.world().skeletons.begin(), runtime.world().skeletons.end(),
                    [&](const auto& skeleton_row) {
                        return std::any_of(
                            skeleton_row.second.joints.begin(), skeleton_row.second.joints.end(),
                            [&](const auto& joint) {
                                const auto separator = joint.id.rfind("::");
                                const auto short_id = separator == std::string::npos
                                    ? joint.id : joint.id.substr(separator + 2);
                                return driver.joint_id == joint.id || driver.joint_id == joint.name
                                    || driver.joint_id == short_id;
                            });
                    });
            });
        if (!has_live_shape && !has_live_joint) {
            std::cerr << "facial control has no loaded shape or joint output: " << control.id << '\n';
            return 27;
        }
        ++covered_facial_controls;
        if (!has_live_shape && has_live_joint) ++joint_only_facial_controls;
    }
    if (covered_facial_controls < 52 || joint_only_facial_controls != 9) {
        std::cerr << "facial output coverage is incomplete: controls=" << covered_facial_controls
                  << " joint_only=" << joint_only_facial_controls << '\n';
        return 27;
    }

    const auto& initial_targets = runtime.world().morph_targets;
    const auto keyed_target_count = std::count_if(
        initial_targets.begin(), initial_targets.end(),
        [](const tc::runtime::MorphTarget& target) { return !target.animation_keys.empty(); });
    if (keyed_target_count == 0) {
        std::cerr << "manifest contains no keyed morph targets\n";
        return 4;
    }

    float authored_skin_micro = 0.0F;
    bool has_skin_surface = false;
    for (const auto& [entity, renderable] : runtime.world().renderables) {
        (void)entity;
        if (renderable.surface_role == "skin") {
            authored_skin_micro = renderable.micro_normal_strength;
            has_skin_surface = true;
            break;
        }
    }
    std::vector<tc::runtime::Matrix4> initial_joint_world;
    for (const auto& [skeleton_id, skeleton] : runtime.world().skeletons) {
        (void)skeleton_id;
        for (const auto& joint : skeleton.joints) initial_joint_world.push_back(joint.world);
    }

    runtime.begin_play();
    double maximum_sampled_weight = 0.0;
    for (int frame = 0; frame < 40; ++frame) {
        runtime.tick(1.0F / 24.0F);
        for (const auto& target : runtime.world().morph_targets) {
            maximum_sampled_weight = std::max(maximum_sampled_weight, std::abs(target.animation_weight));
        }
    }

    if (maximum_sampled_weight <= 0.01) {
        std::cerr << "keyed morph curves loaded but never produced a visible runtime weight\n";
        return 5;
    }

    const bool has_active_facial_control = std::any_of(
        runtime.world().facial_controls.begin(), runtime.world().facial_controls.end(),
        [](const tc::runtime::FacialControl& control) { return control.value > control.minimum + 1.0e-6; });
    if (has_skin_surface && has_active_facial_control) {
        const auto skin = std::find_if(
            runtime.world().renderables.begin(), runtime.world().renderables.end(),
            [](const auto& row) { return row.second.surface_role == "skin"; });
        if (skin == runtime.world().renderables.end() || skin->second.micro_normal_strength <= authored_skin_micro) {
            std::cerr << "active FACS controls did not drive the runtime skin-detail response\n";
            return 6;
        }
        bool expects_forehead = false;
        bool expects_eye = false;
        bool expects_mouth = false;
        for (const auto& control : runtime.world().facial_controls) {
            if (control.value <= control.minimum + 1.0e-6) continue;
            std::string id = control.id;
            std::transform(id.begin(), id.end(), id.begin(), [](unsigned char value) {
                return static_cast<char>(std::tolower(value));
            });
            expects_forehead = expects_forehead || id.find("brow") != std::string::npos || id.find("forehead") != std::string::npos;
            expects_eye = expects_eye || id.find("blink") != std::string::npos || id.find("squint") != std::string::npos
                || id.find("lid") != std::string::npos || id.find("cheek") != std::string::npos;
            expects_mouth = expects_mouth || id.find("mouth") != std::string::npos || id.find("lip") != std::string::npos
                || id.find("smile") != std::string::npos || id.find("frown") != std::string::npos
                || id.find("sneer") != std::string::npos || id.find("jaw") != std::string::npos;
        }
        if ((expects_forehead && skin->second.wrinkle_forehead_weight <= 0.0F)
            || (expects_eye && skin->second.wrinkle_eye_weight <= 0.0F)
            || (expects_mouth && skin->second.wrinkle_mouth_weight <= 0.0F)) {
            std::cerr << "active FACS controls did not drive their regional wrinkle channels\n";
            return 8;
        }
        bool joint_changed = false;
        std::size_t joint_offset = 0;
        for (const auto& [skeleton_id, skeleton] : runtime.world().skeletons) {
            (void)skeleton_id;
            for (std::size_t index = 0; index < skeleton.joints.size(); ++index) {
                const auto& joint = skeleton.joints[index];
                const bool actively_driven = std::any_of(
                    runtime.world().facial_joint_drivers.begin(), runtime.world().facial_joint_drivers.end(),
                    [&](const tc::runtime::FacialJointDriver& driver) {
                        const auto control = std::find_if(
                            runtime.world().facial_controls.begin(), runtime.world().facial_controls.end(),
                            [&](const tc::runtime::FacialControl& value) {
                                return value.rig_id == driver.rig_id && value.id == driver.control_id
                                    && value.value > value.minimum + 1.0e-6;
                            });
                        const auto separator = joint.id.rfind("::");
                        const auto short_id = separator == std::string::npos ? joint.id : joint.id.substr(separator + 2);
                        return control != runtime.world().facial_controls.end()
                            && (driver.joint_id == joint.id || driver.joint_id == joint.name || driver.joint_id == short_id);
                    });
                if (actively_driven && joint.world != initial_joint_world[joint_offset + index]) joint_changed = true;
            }
            joint_offset += skeleton.joints.size();
        }
        if (!joint_changed) {
            std::cerr << "active FACS controls did not drive a corrective skeleton joint\n";
            return 7;
        }
    }

    std::string control_error;
    if (!runtime.set_facial_control("face_facs", "inner_brow_raise_L", 0.72, control_error)
        || !runtime.set_facial_control("face_facs", "blink_L", 0.64, control_error)
        || !runtime.set_facial_control("face_facs", "smile_L", 0.81, control_error)) {
        std::cerr << "direct facial control API failed: " << control_error << '\n';
        return 9;
    }
    runtime.tick(1.0F / 60.0F);
    if (runtime.profile().facial_driver_candidates != runtime.world().facial_joint_drivers.size()
        || runtime.profile().facial_active_drivers < 3
        || runtime.profile().facial_joint_ms < 0.0
        || runtime.profile().facial_lod_level < 0 || runtime.profile().facial_lod_level > 3
        || !std::any_of(runtime.world().facial_joint_drivers.begin(), runtime.world().facial_joint_drivers.end(),
            [](const auto& driver) { return driver.lod_tier == 0; })
        || !std::any_of(runtime.world().facial_joint_drivers.begin(), runtime.world().facial_joint_drivers.end(),
            [](const auto& driver) { return driver.lod_tier == 2; })) {
        std::cerr << "facial driver profiling did not report the bounded native evaluation\n";
        return 13;
    }
    const auto driven_skin = std::find_if(
        runtime.world().renderables.begin(), runtime.world().renderables.end(),
        [](const auto& row) { return row.second.surface_role == "skin"; });
    if (driven_skin == runtime.world().renderables.end()
        || driven_skin->second.wrinkle_forehead_weight < 0.7F
        || driven_skin->second.wrinkle_eye_weight < 0.6F
        || driven_skin->second.wrinkle_mouth_weight < 0.8F
        || driven_skin->second.wrinkle_forehead_texture.empty()
        || driven_skin->second.wrinkle_eye_texture.empty()
        || driven_skin->second.wrinkle_mouth_texture.empty()) {
        std::cerr << "direct facial controls did not activate the three textured wrinkle regions: "
                  << driven_skin->second.wrinkle_forehead_weight << ','
                  << driven_skin->second.wrinkle_eye_weight << ','
                  << driven_skin->second.wrinkle_mouth_weight << " textures="
                  << !driven_skin->second.wrinkle_forehead_texture.empty() << ','
                  << !driven_skin->second.wrinkle_eye_texture.empty() << ','
                  << !driven_skin->second.wrinkle_mouth_texture.empty() << '\n';
        return 10;
    }
    if (driven_skin->second.character_surface_quality.empty()
        || driven_skin->second.character_surface_fallback.empty()
        || driven_skin->second.character_texture_limit == 0) {
        std::cerr << "native runtime did not load the character surface quality contract\n";
        return 14;
    }
    const auto near_surface = resolve_character_surface_lod(driven_skin->second, 1.0);
    const auto medium_surface = resolve_character_surface_lod(driven_skin->second, 12.0);
    const auto far_surface = resolve_character_surface_lod(driven_skin->second, 25.0);
    if (near_surface.quality != "cinematic" || medium_surface.quality != "medium" ||
        medium_surface.micro_normal_strength >= near_surface.micro_normal_strength ||
        far_surface.quality != "low" || far_surface.shading_model != "pbr" ||
        far_surface.subsurface_weight != 0.0F || far_surface.micro_normal_strength != 0.0F) {
        std::cerr << "distance-based character surface LOD did not preserve the expected quality tiers\n";
        return 15;
    }
    const auto eye_surface = std::find_if(
        runtime.world().renderables.begin(), runtime.world().renderables.end(),
        [](const auto& row) { return row.second.surface_role == "eye_iris"; });
    if (eye_surface == runtime.world().renderables.end()) {
        std::cerr << "runtime character has no iris surface for pupil adaptation\n";
        return 11;
    }
    const auto eye_entity = eye_surface->first;
    const float neutral_pupil = eye_surface->second.pupil_radius;
    for (auto& [entity, light] : runtime.world().lights) {
        (void)entity;
        light.enabled = true;
        light.intensity = 18.0F;
    }
    for (int frame = 0; frame < 8; ++frame) runtime.tick(0.1F);
    const float bright_pupil = runtime.world().renderables.at(eye_entity).pupil_radius;
    for (auto& [entity, light] : runtime.world().lights) {
        (void)entity;
        light.intensity = 0.0F;
    }
    for (int frame = 0; frame < 8; ++frame) runtime.tick(0.1F);
    const float dark_pupil = runtime.world().renderables.at(eye_entity).pupil_radius;
    if (!(bright_pupil < neutral_pupil && dark_pupil > bright_pupil)) {
        std::cerr << "pupil adaptation did not constrict and dilate: "
                  << neutral_pupil << ',' << bright_pupil << ',' << dark_pupil << '\n';
        return 12;
    }

    if (!runtime.set_facial_control("face_facs", "jaw_left", 0.8, control_error)
        || !runtime.set_facial_control("face_facs", "jaw_right", 0.3, control_error)) {
        std::cerr << "opposed facial control setup failed: " << control_error << '\n';
        return 16;
    }
    auto output_weight = [&](const std::string& control_id) {
        const auto source = std::find_if(
            runtime.world().facial_controls.begin(), runtime.world().facial_controls.end(),
            [&](const tc::runtime::FacialControl& row) { return row.rig_id == "face_facs" && row.id == control_id; });
        if (source == runtime.world().facial_controls.end() || source->outputs.empty()) return -1.0;
        const auto target = std::find_if(
            runtime.world().morph_targets.begin(), runtime.world().morph_targets.end(),
            [&](const tc::runtime::MorphTarget& row) {
                return row.deformer_id == source->deformer_id && row.id == source->outputs.front().target_id;
            });
        return target == runtime.world().morph_targets.end() ? -1.0 : target->weight;
    };
    const double jaw_left_weight = output_weight("jaw_left");
    const double jaw_right_weight = output_weight("jaw_right");
    if (jaw_left_weight >= 0.0 && (std::abs(jaw_left_weight - 0.5) > 1.0e-5 || jaw_right_weight > 1.0e-5)) {
        std::cerr << "native facial interaction policy did not cancel opposed jaw controls: "
                  << jaw_left_weight << ',' << jaw_right_weight << '\n';
        return 17;
    }

    const auto tongue_surface = std::find_if(
        runtime.world().renderables.begin(), runtime.world().renderables.end(),
        [](const auto& row) { return row.second.surface_role == "tongue"; });
    const auto teeth_surface = std::find_if(
        runtime.world().renderables.begin(), runtime.world().renderables.end(),
        [](const auto& row) { return row.second.surface_role == "teeth"; });
    if (tongue_surface == runtime.world().renderables.end()
        || teeth_surface == runtime.world().renderables.end()) {
        std::cerr << "runtime character has no tongue or teeth surfaces for wet-mouth response\n";
        return 18;
    }
    const auto tongue_entity = tongue_surface->first;
    const auto teeth_entity = teeth_surface->first;
    const float neutral_tongue_roughness = tongue_surface->second.authored_clear_coat_roughness;
    const float neutral_teeth_roughness = teeth_surface->second.authored_clear_coat_roughness;
    if (!runtime.set_facial_control("face_facs", "jaw_open", 0.2, control_error)
        || !runtime.set_facial_control("face_facs", "tongue_out", 1.0, control_error)) {
        std::cerr << "native oral contact control setup failed: " << control_error << '\n';
        return 19;
    }
    runtime.tick(1.0F / 60.0F);
    if (runtime.world().oral_cavity_profiles.empty()
        || runtime.profile().facial_oral_contact_profiles != runtime.world().oral_cavity_profiles.size()
        || runtime.profile().facial_oral_contact_corrections == 0) {
        std::cerr << "native tongue evaluation did not apply oral cavity contact: profiles="
                  << runtime.profile().facial_oral_contact_profiles << " corrections="
                  << runtime.profile().facial_oral_contact_corrections << '\n';
        return 20;
    }
    if (runtime.world().renderables.at(tongue_entity).clear_coat_roughness <= neutral_tongue_roughness
        || runtime.world().renderables.at(teeth_entity).clear_coat_roughness <= neutral_teeth_roughness) {
        std::cerr << "native mouth surfaces did not respond to jaw and tongue exposure\n";
        return 21;
    }
    const tc::runtime::WorldVector3 left_eye{-0.032, 1.62, 0.08};
    const tc::runtime::WorldVector3 right_eye{0.032, 1.62, 0.08};
    tc::runtime::WorldVector3 gaze_target{0.30, 1.78, 1.0};
    if (!runtime.look_at_facial_target(
            "face_facs", left_eye, right_eye, gaze_target, 38.0, 28.0, control_error)) {
        std::cerr << "native binocular gaze API failed: " << control_error << '\n';
        return 24;
    }
    const auto gaze_control_value = [&](const std::string& id) {
        const auto found = std::find_if(
            runtime.world().facial_controls.begin(), runtime.world().facial_controls.end(),
            [&](const tc::runtime::FacialControl& row) { return row.rig_id == "face_facs" && row.id == id; });
        return found == runtime.world().facial_controls.end() ? -1.0 : found->value;
    };
    if (gaze_control_value("eye_look_in_L") <= 0.0
        || gaze_control_value("eye_look_out_R") <= 0.0
        || gaze_control_value("eye_look_up_L") <= 0.0) {
        std::cerr << "native binocular gaze did not drive the expected semantic FACS controls\n";
        return 24;
    }
    const auto stable_profile_count = runtime.world().oral_cavity_profiles.size();
    const auto stable_control_count = runtime.world().facial_controls.size();
    const auto stable_driver_count = runtime.world().facial_joint_drivers.size();
    double maximum_facial_ms = 0.0;
    double accumulated_facial_ms = 0.0;
    double maximum_gaze_ms = 0.0;
    constexpr int sustained_frames = 600;
    for (int frame = 0; frame < sustained_frames; ++frame) {
        gaze_target.x = frame % 2 == 0 ? 0.30 : -0.30;
        const auto gaze_started = std::chrono::steady_clock::now();
        if (!runtime.look_at_facial_target(
                "face_facs", left_eye, right_eye, gaze_target, 38.0, 28.0, control_error)) {
            std::cerr << "sustained native binocular gaze failed: " << control_error << '\n';
            return 25;
        }
        const auto gaze_finished = std::chrono::steady_clock::now();
        maximum_gaze_ms = std::max(
            maximum_gaze_ms,
            std::chrono::duration<double, std::milli>(gaze_finished - gaze_started).count());
        runtime.tick(1.0F / 60.0F);
        maximum_facial_ms = std::max(maximum_facial_ms, runtime.profile().facial_joint_ms);
        accumulated_facial_ms += runtime.profile().facial_joint_ms;
    }
    if (runtime.world().oral_cavity_profiles.size() != stable_profile_count
        || runtime.world().facial_controls.size() != stable_control_count
        || runtime.world().facial_joint_drivers.size() != stable_driver_count
        || maximum_facial_ms >= 5.0 || maximum_gaze_ms >= 5.0
        || runtime.profile().facial_gaze_ms >= 5.0
        || runtime.profile().facial_gaze_solves < static_cast<std::uint64_t>(sustained_frames + 1)) {
        std::cerr << "sustained native facial evaluation grew state or exceeded budget: facial_ms="
                  << maximum_facial_ms << " gaze_ms=" << maximum_gaze_ms << '\n';
        return 22;
    }

    // Exercise root-pinned Groom dynamics through sustained parent motion.
    // State containers must remain fixed and each solve must stay well below
    // the frame budget; dense strand deformation itself remains GPU-side.
    if (!runtime.world().groom_simulations.empty()) {
        const auto stable_simulation_count = runtime.world().groom_simulations.size();
        const auto groom_entity = runtime.world().groom_simulations.begin()->first;
        const auto attachment = runtime.world().attachments.find(groom_entity);
        const auto motion_entity = attachment == runtime.world().attachments.end()
            ? groom_entity : attachment->second.parent;
        auto& motion_transform = runtime.world().transforms.at(motion_entity);
        const auto initial_motion_position = motion_transform.position;
        double maximum_groom_ms = 0.0;
        double maximum_tip_displacement = 0.0;
        for (int frame = 0; frame < sustained_frames; ++frame) {
            motion_transform.position.x = initial_motion_position.x + std::sin(frame * 0.075) * 0.08;
            runtime.tick(1.0F / 60.0F);
            maximum_groom_ms = std::max(maximum_groom_ms, runtime.profile().groom_simulation_ms);
            const auto& displacement = runtime.world().renderables.at(groom_entity).groom_displacement;
            maximum_tip_displacement = std::max(maximum_tip_displacement,
                static_cast<double>(std::sqrt(
                    displacement.x * displacement.x + displacement.y * displacement.y
                    + displacement.z * displacement.z)));
        }
        motion_transform.position = initial_motion_position;
        if (runtime.world().groom_simulations.size() != stable_simulation_count
            || runtime.profile().groom_simulated_entities != stable_simulation_count
            || maximum_tip_displacement <= 1.0e-5 || maximum_tip_displacement > 0.181
            || maximum_groom_ms >= 5.0) {
            std::cerr << "sustained native Groom simulation grew state or exceeded bounds: count="
                      << runtime.world().groom_simulations.size() << " max_ms=" << maximum_groom_ms
                      << " displacement=" << maximum_tip_displacement << '\n';
            return 26;
        }
    }

    std::cout << "keyed_targets=" << keyed_target_count
              << " maximum_sampled_weight=" << maximum_sampled_weight
              << " oral_corrections=" << runtime.profile().facial_oral_contact_corrections
              << " average_facial_ms=" << accumulated_facial_ms / sustained_frames
              << " maximum_facial_ms=" << maximum_facial_ms
              << " maximum_gaze_ms=" << maximum_gaze_ms
              << " covered_controls=" << covered_facial_controls
              << " joint_only_controls=" << joint_only_facial_controls << '\n';
    return 0;
}
