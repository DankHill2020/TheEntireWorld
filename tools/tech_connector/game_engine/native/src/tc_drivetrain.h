#pragma once

#include "tc_drivetrain_types.h"

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <numbers>
#include <stdexcept>
#include <unordered_set>

namespace tc::runtime::drivetrain {

template <typename SlipSettings>
inline void validate_slip_settings(const SlipSettings& a, const char* message) {
    if (!(std::isfinite(a.slip_limit) && std::isfinite(a.slip_restore)
          && a.slip_restore >= 0. && a.slip_restore < a.slip_limit && a.slip_limit <= 1.
          && std::isfinite(a.min_speed) && a.min_speed > 0.
          && std::isfinite(a.release_rate) && a.release_rate > 0.
          && std::isfinite(a.apply_rate) && a.apply_rate > 0.))
        throw std::runtime_error(message);
}

inline void validate(const AbsSettings& a) {
    validate_slip_settings(a, "Invalid ABS thresholds, minimum speed or pressure rates");
}

inline void validate(const TractionControlSettings& s) {
    validate_slip_settings(s, "Invalid traction control thresholds, minimum speed or torque rates");
}

inline void validate(const TorqueSplitSettings& s) {
    if (s.axles.empty() || !(s.center_lock >= 0. && s.center_lock <= 1.))
        throw std::runtime_error("A torque split needs driven axles and a center lock between zero and one");
    double total = 0.;
    std::unordered_set<std::string> names;
    for (const auto& a : s.axles) {
        if (a.axle.empty() || a.axle.front() == ' ' || a.axle.back() == ' ' ||
            std::any_of(a.axle.begin(), a.axle.end(), [](unsigned char c) { return c < 32; }) ||
            !names.insert(a.axle).second)
            throw std::runtime_error("Invalid or duplicate torque split axle name");
        if (!(a.share >= 0. && a.share <= 1. && a.lock >= 0. && a.lock <= 1.))
            throw std::runtime_error("Axle torque shares and locks must be between zero and one");
        total += a.share;
    }
    if (std::abs(total - 1.) > 1.e-9)
        throw std::runtime_error("Axle torque shares must sum to one");
}

inline void validate(const TorqueSplitSettings& s, const std::vector<std::string>& driven_axles) {
    validate(s);
    std::unordered_set<std::string> missing(driven_axles.begin(), driven_axles.end());
    for (const auto& a : s.axles) {
        if (!missing.erase(a.axle))
            throw std::runtime_error("Torque split names an axle with no driven wheels");
    }
    if (!missing.empty())
        throw std::runtime_error("Torque split omits a driven axle");
}

inline void validate(const DrivetrainSettings& d) {
    for (double scalar : {d.idle_rpm, d.upshift_rpm, d.downshift_rpm, d.redline_rpm, d.shift_time,
                         d.final_drive, d.reverse_ratio, d.efficiency, d.wheel_inertia, d.friction,
                         d.longitudinal_stiffness, d.cornering_stiffness, d.differential_lock,
                         d.camber_stiffness}) {
        if (!std::isfinite(scalar)) throw std::runtime_error("Non-finite drivetrain setting");
    }
    if (!(d.idle_rpm > 0. && d.idle_rpm < d.downshift_rpm && d.downshift_rpm < d.upshift_rpm
          && d.upshift_rpm <= d.redline_rpm && d.shift_time >= 0. && d.final_drive > 0.
          && d.reverse_ratio > 0. && d.efficiency > 0. && d.efficiency <= 1.
          && d.wheel_inertia > 0. && d.friction >= 0. && d.longitudinal_stiffness > 0.
          && d.cornering_stiffness > 0. && d.differential_lock >= 0. && d.differential_lock <= 1.
          && d.camber_stiffness >= 0. && !d.forward_gears.empty() && d.torque_curve.size() >= 2))
        throw std::runtime_error("Invalid drivetrain: check RPM thresholds, gear ratios, tire and engine data");
    double previous = 0.;
    for (double ratio : d.forward_gears) {
        if (!(std::isfinite(ratio) && ratio > 0. && (previous == 0. || ratio < previous)))
            throw std::runtime_error("Forward gear ratios must be positive and strictly descending");
        previous = ratio;
    }
    previous = -1.;
    for (const auto& [rpm, torque] : d.torque_curve) {
        if (!(std::isfinite(rpm) && rpm >= 0. && rpm > previous && std::isfinite(torque) && torque >= 0.))
            throw std::runtime_error("Engine torque curve needs increasing RPM and non-negative torque");
        previous = rpm;
    }
}

inline double engine_torque(const DrivetrainSettings& d, double rpm) {
    const auto& curve = d.torque_curve;
    auto upper = std::lower_bound(curve.begin(), curve.end(), rpm,
        [](const auto& point, double value) { return point.first < value; });
    if (upper == curve.begin()) return upper->second;
    if (upper == curve.end()) return curve.back().second;
    const auto& low = *(upper - 1);
    const double blend = (rpm - low.first) / (upper->first - low.first);
    return low.second + (upper->second - low.second) * blend;
}

// One equivalent differential across the driven wheels. Launch clutch permits
// sub-idle road speed. A gear change interrupts torque for shift_time seconds.
inline void shift(const DrivetrainSettings& d, DrivetrainState& state, double mean_driven_omega,
                  double throttle, double dt, double road_omega, double resistance_watts = 0.) {
    const int gears = static_cast<int>(d.forward_gears.size());
    if (state.gear != -1 && (state.gear < 1 || state.gear > gears))
        throw std::runtime_error("Gear index outside available transmission ratios");
    state.mean_omega = mean_driven_omega;
    state.shift_remaining = std::max(0., state.shift_remaining - dt);
    const auto ratio = [&](int gear) {
        return d.final_drive * (gear == -1 ? -d.reverse_ratio : d.forward_gears[static_cast<std::size_t>(gear - 1)]);
    };
    const auto shaft_rpm = [&](int gear) {
        return mean_driven_omega * ratio(gear) * (30. / std::numbers::pi);
    };
    if ((throttle < 0. && state.gear > 0) || (throttle > 0. && state.gear < 0)) {
        state.gear = throttle < 0. ? -1 : 1;
        state.shift_remaining = std::abs(mean_driven_omega) > .1 ? d.shift_time : 0.;
    } else if (state.gear > 0 && state.shift_remaining == 0.) {
        // Use speed over ground for automatic shifts. Spinning or locked wheels
        // otherwise cause successive shifts in opposite directions.
        const double rpm = road_omega * ratio(state.gear) * (30. / std::numbers::pi);
        if (state.gear < gears && rpm >= d.upshift_rpm) {
            // A taller gear that cannot sustain the road load immediately
            // sheds speed under light power, leading to repeated downshifts.
            const double next = ratio(state.gear + 1);
            const double projected = std::clamp(road_omega * next * (30. / std::numbers::pi),
                                                d.idle_rpm, d.redline_rpm);
            const double available = engine_torque(d, projected) * std::min(1., throttle)
                                   * d.efficiency * next * std::max(0., road_omega);
            if (throttle == 0. || available >= resistance_watts) {
                ++state.gear;
                state.shift_remaining = d.shift_time;
            }
        } else if (state.gear > 1 && rpm <= d.downshift_rpm
                   && road_omega * ratio(state.gear - 1) * (30. / std::numbers::pi) < .90 * d.upshift_rpm) {
            --state.gear;
            state.shift_remaining = d.shift_time;
        }
    }
    const double coupled = shaft_rpm(state.gear);
    state.rpm = std::clamp(coupled, d.idle_rpm, d.redline_rpm);
    state.output_torque = (state.shift_remaining > 0. || coupled >= d.redline_rpm) ? 0. :
        std::min(1., std::abs(throttle)) * engine_torque(d, state.rpm) * ratio(state.gear) * d.efficiency;
    state.raw_output_torque = state.output_torque;
}

inline void shift(const DrivetrainSettings& d, DrivetrainState& state, double mean_driven_omega,
                  double throttle, double dt) {
    shift(d, state, mean_driven_omega, throttle, dt, mean_driven_omega);
}

// Integrate only the speed disparity. Each factor is in [0, 1/dt],
// so viscous correction alone cannot overshoot, even on a slow frame.
inline double coupling_gain(double lock, double dt) {
    return lock > 0. && dt > 0. ? -std::expm1(-20. * lock * dt) / dt : 0.;
}

// Equal wheel inertia: center coupling acts between axle means, axle
// coupling acts on wheel deviations within an axle. These are orthogonal.
// The differential input speed uses torque shares, but center coupling
// must use the wheel-count-weighted mean or it would inject net torque.
inline double axle_torque(const DrivetrainSettings& d, const DrivetrainState& state,
                          double omega, std::size_t driven_count, double axle_mean,
                          std::size_t axle_count, double driven_mean, double share,
                          double axle_lock, double center_lock, double dt) {
    if (!axle_count || axle_count > driven_count) return 0.;
    const double center = coupling_gain(center_lock, dt) * (driven_mean - axle_mean);
    const double axle = coupling_gain(axle_lock, dt) * (axle_mean - omega);
    return state.output_torque * share / static_cast<double>(axle_count)
         + d.wheel_inertia * (center + axle);
}

// Return the fraction of the current service pedal request to transmit.
// Project onto the direction of travel so reverse locking also releases.
inline double abs_pressure(const AbsSettings& a, double previous_pressure, double pedal,
                           double omega, double radius, double longitudinal_speed,
                           double normal_load, double dt) {
    const double speed = std::abs(longitudinal_speed);
    if (pedal <= 0. || normal_load <= 0. || speed < a.min_speed || speed == 0.) return 1.;
    const double slip = 1. - omega * radius / longitudinal_speed;
    double pressure = previous_pressure;
    if (slip >= a.slip_limit) pressure -= a.release_rate * dt;
    else if (slip <= a.slip_restore) pressure += a.apply_rate * dt;
    return std::clamp(pressure, 0., 1.);
}

// Angular impulse after tire contact. Use the *post-contact* means of
// equal-inertia wheels, computed before applying any of these corrections.
// The center removes axle mean differences without constraining open axles.
inline double lock_torque(const DrivetrainSettings& d, double omega, double axle_mean,
                          double driven_mean, bool locked, bool center_locked, double dt) {
    if (!(locked || center_locked) || dt <= 0.) return 0.;
    const double delta = locked ? ((center_locked ? driven_mean : axle_mean) - omega)
                                : (driven_mean - axle_mean);
    return d.wheel_inertia * delta / dt;
}

// Positive only for spin in the requested propulsion direction. A low-speed
// denominator floor permits finite slip measurement while launching.
inline double traction_slip(const TractionControlSettings& s, double drive_torque, double omega,
                            double radius, double longitudinal_speed, double normal_load) {
    if (normal_load <= 0. || drive_torque == 0.) return 0.;
    const double delta = omega * radius - longitudinal_speed;
    return std::max(0., drive_torque < 0. ? -delta : delta)
         / std::max(s.min_speed, std::abs(longitudinal_speed));
}

inline double traction_multiplier(const TractionControlSettings& s, double previous_multiplier,
                                  double drive_torque, double worst_slip, double dt) {
    double multiplier = previous_multiplier;
    // On overrun, rebuild at the normal rate rather than letting a one-tick
    // rev limiter cut restore all power at once.
    if (drive_torque == 0. || worst_slip <= s.slip_restore) multiplier += s.apply_rate * dt;
    else if (worst_slip >= s.slip_limit) multiplier -= s.release_rate * dt;
    return std::clamp(multiplier, 0., 1.);
}

inline double wheel_torque(const DrivetrainSettings& d, const DrivetrainState& state,
                           double wheel_omega, std::size_t driven_count, double dt = 1. / 60.) {
    if (!driven_count) return 0.;
    // Exact viscous decay never reverses the disparity, even on slow frames.
    const double gain = coupling_gain(d.differential_lock, dt);
    return state.output_torque / static_cast<double>(driven_count) +
        gain * d.wheel_inertia * (state.mean_omega - wheel_omega);
}

inline TireState evaluate(const DrivetrainSettings& d, double omega, double drive_torque,
                          double brake_limit_nm, double radius, double normal_load,
                          double longitudinal_speed, double lateral_speed, double mass_share,
                          double dt, double camber = 0., double ground_grip = 1.) {
    TireState t{};
    t.input_omega = omega;
    t.drive_torque = drive_torque;
    t.normal_load = std::max(0., normal_load);
    t.longitudinal_speed = longitudinal_speed;
    t.lateral_speed = lateral_speed;
    t.camber = camber;
    const double speed = std::max(1., std::abs(longitudinal_speed));
    const double capacity = t.normal_load * d.friction * ground_grip;
    if (t.normal_load > 0.) {
        t.slip_ratio = (omega * radius - longitudinal_speed) / speed;
        t.slip_angle = std::atan2(lateral_speed, speed);
    }

    // Solve the end-of-tick tire speed and reaction together. Scaling both
    // stiffnesses inside this solve keeps the brake lock test consistent with
    // the actual grip available in a combined braking and cornering manoeuvre.
    const double angular_step = dt / d.wheel_inertia;
    const double body_step = dt / mass_share;
    const double unbraked_omega = omega + drive_torque * angular_step;
    const double kx = d.longitudinal_stiffness * t.normal_load / speed;
    const double ky = d.cornering_stiffness * t.normal_load / speed;
    // Reuse the slip regularization band to bring camber thrust to zero at rest.
    const double rolling = std::abs(longitudinal_speed) / speed;
    const double side_demand = t.normal_load * (rolling * d.camber_stiffness * std::sin(camber)
                                                - d.cornering_stiffness * t.slip_angle);
    const auto contact = [&](double fraction) {
        const double stiffness = fraction * kx / (1. + fraction * kx * body_step);
        const double hold = -unbraked_omega / angular_step - radius * stiffness * longitudinal_speed;
        t.brake_torque = std::clamp(hold, -brake_limit_nm, brake_limit_nm);
        t.omega = (t.brake_torque - hold) * angular_step / (1. + stiffness * radius * radius * angular_step);
        t.longitudinal_force = stiffness * (radius * t.omega - longitudinal_speed);
        t.lateral_force = fraction * side_demand / (1. + fraction * ky * body_step);
        return t.longitudinal_force * t.longitudinal_force + t.lateral_force * t.lateral_force <= capacity * capacity;
    };
    if (capacity == 0.) {
        contact(0.);
    } else if (!contact(1.)) {
        // Both component magnitudes grow monotonically with fraction, including
        // the transition between static brake lock and wheel rotation.
        double low = 0., high = 1.;
        for (int i = 0; i < 36; ++i) {
            const double mid = (low + high) * .5;
            if (contact(mid)) low = mid;
            else high = mid;
        }
        contact(low);
    }
    t.free_omega = t.omega;
    return t;
}

}  // namespace tc::runtime::drivetrain
