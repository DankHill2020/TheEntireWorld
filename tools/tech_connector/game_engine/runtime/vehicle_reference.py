"""Editable SI reference rigs. See VEHICLE_RIG_AUDIT.md for data and estimates.

Use the published unladen dimensions for starting geometry. Neither the
suspension hardpoints nor tire force curves are OEM calibration data.
"""
from __future__ import annotations

import math

from .tc_vehicle_dynamics_service import vehicle_rig_preset
from .vehicle_linkage import fit_steering_linkage, fit_turning_circle, with_vehicle_linkage

REFERENCE_VEHICLES = {
    "mx5_2020_at": "2020 MX-5 Sport 6AT · 4 wheels",
    "mtvr_mk23": "MTVR MK23 · 6 wheels",
}


def _torque_at_power(hp, rpm):
    return hp * 745.699872 * 30. / (math.pi * rpm)


def vehicle_reference_rig(reference: str, *, fit_published_turn: bool = False) -> dict:
    """Make a fresh, adjustable vehicle definition without any special runtime path."""
    if reference not in REFERENCE_VEHICLES:
        raise ValueError("Choose a reference from " + ", ".join(REFERENCE_VEHICLES))
    truck = reference == "mtvr_mk23"
    rig = vehicle_rig_preset(3 if truck else 2)
    if truck:
        mass, base, front, rear = 12655., 4.673, 2.052, 2.052
        # Rear spacing, weight distribution and reductions remain estimates.
        # Michelin XZL single fitment, 7.5 bar. Convert the rated static
        # deflection into a secant stiffness, not a curb-load offset.
        axles = {"front": base/2, "middle": -base/2 + .80, "rear": -base/2 - .80}
        radius, rest, travel, sag = 1.343 / 2., .43, .24, .135
        stiffness = 6500. * 9.81 / (radius - .609)
        shares = {"front": .32, "middle": .34, "rear": .34}
        front_share, height, brake = 1./3., 1.08, 15500.
        geometry = dict(arm_length=.68, upper_arm_length=.55, upright_height=.46,
                        steering_arm=.23, shaft_length=.81, max_plunge=.04,
                        caster=4., static_camber=-.3, max_outboard_angle=53.)
        drive = dict(idle_rpm=650., downshift_rpm=970., upshift_rpm=2000., redline_rpm=2200.,
                     shift_time=.26, final_drive=7.1, reverse_ratio=4.8, wheel_inertia=38.,
                     efficiency=.86, friction=.82, differential_lock=.18,
                     forward_gears=[7.63, 3.51, 1.91, 1.43, 1., .74, .64],
                     torque_curve=[[650, 930], [1200, 1900], [1600, 1850],
                                   [2100, _torque_at_power(440, 2100)], [2200, 1280]])
    else:
        inch = .0254
        mass, base = 2403 * .45359237, 90.9 * inch
        front, rear = 58.9 * inch, 59.17 * inch
        axles = {"front": base/2, "rear": -base/2}
        radius, rest, travel, sag = 8 * inch + .195 * .50, .27, .15, .08
        front_share, height, brake = .53, .46, 1400.
        stiffness = 215000.  # Assumed at road pressure, N/m per tire.
        shares = {"rear": 1.}
        geometry = dict(arm_length=.43, upper_arm_length=.345, upright_height=.29,
                        steering_arm=.15, shaft_length=.59, caster=5.5, static_camber=-.6)
        drive = dict(idle_rpm=800., downshift_rpm=2200., upshift_rpm=7050., redline_rpm=7500.,
                     shift_time=.17, final_drive=3.583, reverse_ratio=3.168, wheel_inertia=1.14,
                     forward_gears=[3.538, 2.060, 1.404, 1., .713, .582],
                     torque_curve=[[800, 104], [2000, 174], [4000, 151 * 1.35581795],
                                   [7000, _torque_at_power(181, 7000)], [7500, 153]])
    rig.update(mass=mass, maximum_steer_angle=32. if truck else 38., drivetrain=drive,
               center_of_mass_offset=[0., height, base * (front_share - .5)],
               anti_roll_stiffness=44000. if truck else 6700.,
               aerodynamic_drag=4.8 if truck else .37, rolling_resistance=.022 if truck else .013)
    # The reference vehicles run with open axle differentials. The
    # transfer case proportion is independent of the static weight split.
    rig["abs"] = {}
    rig["traction_control"] = {}
    # MX-5 cold road placard. The MTVR uses CTIS, so use the Michelin
    # 13 t single-axle table entry as a baseline, not a CTIS schedule.
    pressure = 750. if truck else 200.
    rig["torque_split"] = {"center_lock": 0., "axles": [
        {"axle": key, "share": value, "lock": 0.} for key, value in shares.items()
    ]}
    axle_loads = dict.fromkeys(axles, 0.)
    for wheel in rig["wheels"]:
        axle = wheel["axle"]
        track = front if axle == "front" else rear
        x = math.copysign(.5 * track, wheel["mount_position"][0])
        # The chassis origin is ground level at design ride height.
        share = front_share / 2 if axle == "front" else (1. - front_share) / (len(rig["wheels"]) - 2)
        sprung_mass = mass * share
        spring = sprung_mass * 9.81 / sag
        axle_loads[axle] += sprung_mass * 9.81
        loaded_radius = radius - sprung_mass * 9.81 / stiffness
        wheel.update(mount_position=[x, loaded_radius + rest - sag, axles[axle]], radius=radius,
                     tire_width=.438 if truck else .195, radial_stiffness=stiffness,
                     pressure_kpa=pressure, reference_pressure_kpa=pressure,
                     suspension_rest_length=rest, suspension_travel=travel, spring_stiffness=spring,
                     spring_damping=1.2 * math.sqrt(spring * sprung_mass),
                     brake_torque=brake, driven=truck or axle != "front")
    linked = with_vehicle_linkage(rig, **geometry)
    if fit_published_turn:
        # Curb-to-curb includes the outside of the tread. The section width
        # approximates tread width when a measured tread profile is unavailable.
        return fit_turning_circle(linked, 26. if truck else 30.8 * .3048, linked["wheels"][0]["tire_width"],
                                  ride_compression=sag, axle_loads=axle_loads)
    return fit_steering_linkage(linked)
