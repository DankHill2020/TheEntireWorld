#pragma once

#include <string>
#include <utility>
#include <vector>

namespace tc::runtime {

// Optional SI drivetrain. Speed breakpoints are engine RPM, torques in Nm.
// Wheel inertia is in kg*m^2. Tire stiffnesses are normalized by normal load.
struct DrivetrainSettings {
    double idle_rpm{850.}, upshift_rpm{5400.}, downshift_rpm{1900.}, redline_rpm{6200.};
    double shift_time{.18}, final_drive{3.6}, reverse_ratio{3.2}, efficiency{.90};
    double wheel_inertia{1.35}, friction{1.}, longitudinal_stiffness{11.}, cornering_stiffness{8.};
    double differential_lock{}, camber_stiffness{.9};
    std::vector<double> forward_gears{3.6, 2.05, 1.36, 1., .82};
    std::vector<std::pair<double, double>> torque_curve{
        {850., 145.}, {2200., 225.}, {4000., 250.}, {5400., 214.}, {6200., 175.}
    };
};

// One axle entry per driven axle, with share in [0,1]. Shares sum to one.
// Numeric lock controls viscous coupling. The separate flags enforce rigid speed constraints.
struct AxleSplit {
    std::string axle;
    double share{}, lock{};
    bool locked{};
};

struct TorqueSplitSettings {
    double center_lock{};
    std::vector<AxleSplit> axles;
    bool center_locked{};
};

// Slip thresholds are dimensionless. Speed is m/s, pressure rates are
// fractions of the requested brake pressure per second.
struct AbsSettings {
    double slip_limit{.18}, slip_restore{.10}, min_speed{2.};
    double release_rate{16.}, apply_rate{5.};
};

// Minimum speed is a slip denominator floor in m/s. Rates are fractions
// of available transmission torque per second.
struct TractionControlSettings {
    double slip_limit{.18}, slip_restore{.10}, min_speed{2.};
    double release_rate{8.}, apply_rate{2.};
};

struct DrivetrainState {
    int gear{1}; // Forward gears are one-based. Reverse is -1.
    double rpm{}, shift_remaining{}, mean_omega{}, output_torque{};
    double raw_output_torque{}, traction_before{1.}, traction_multiplier{1.}, traction_slip{};
};

struct TireState {
    double omega{}, drive_torque{}, brake_torque{}, slip_ratio{}, slip_angle{};
    double longitudinal_force{}, lateral_force{}, longitudinal_speed{}, lateral_speed{}, normal_load{};
    double camber{}, input_omega{};
    double free_omega{}, lock_torque{};
};

}  // namespace tc::runtime
