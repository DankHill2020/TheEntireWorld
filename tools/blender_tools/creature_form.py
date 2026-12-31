"""Editable stylized quadrupeds for the Blender assembly planner.

All positions are in a right-handed, Z-up frame. A relaxed animal looks
toward -Y. Face details share a single local frame so scaling the head
never leaves its eyes or ears behind. The caller handles mesh style,
palette, final size and translation.
"""

from __future__ import annotations

import math


_SIDES = (("L", 1), ("R", -1))


def _eyes(form, place):
    """Layer the eyes on their local facial tangents, including a shared light direction."""
    scale = form["eye_scale"]
    for side, sign in _SIDES:
        # The surface faces away from the centreline under each eye.
        angle = math.radians(sign * 23)
        c, s = math.cos(angle), math.sin(angle)

        def layer(name, material, forward, height, width, depth, length, across=0):
            x = sign * .278 + scale * (across * c + forward * s)
            y = -.416 + scale * (across * s - forward * c)
            place(name + "_" + side, "oval", material, (x, y, .035 + scale * height),
                  (scale * width, scale * depth, scale * length), (0, 0, sign * 23))

        layer("Eye", "Eye", .016, 0, .23, .145, .274)
        layer("Iris", "Iris", .065, -.016, .187, .084, .207, -.008 * sign)
        layer("Pupil", "Eye", .084, .004, .142, .066, .176, -.014 * sign)
        layer("Catchlight", "Shine", .106, .052, .058, .047, .058, -.034)
        layer("Brow", "Hair", -.048, .19, .121, .076, .05)
        place("Blush_" + side, "oval", "Blush", (.37 * sign, -.375, -.143),
              (.134, .082, .066), (14, 0, sign * 33))


def _muzzle(snout, place):
    if snout == "beak":
        place("LowerBeak", "tuft", "Dark", (0, -.536, -.155),
              (.225, .132, .284), (83, 0, 0))
        place("UpperBeak", "tuft", "Accent", (0, -.55, -.091),
              (.262, .192, .33), (97, 0, 0))
        return
    length = .392 if snout == "long" else .212
    for side, sign in _SIDES:
        place("Muzzle_" + side, "oval", "Light",
              (.082 * sign, -.371 - length / 2, -.131), (.244, length, .216))
    place("Nose", "head", "Dark", (0, -.329 - length, -.077), (.169, .128, .118))


def _crown(form, place):
    ears = form["ears"]
    for side, sign in _SIDES:
        if ears != "none":
            rounded = ears == "round"
            height, tilt = {"round": (.38, 38), "pointed": (.56, 23), "long": (.88, 13)}[ears]
            shape = "oval" if rounded else "ear"
            centre = (sign * .443, -.009, .233 + height * .39)
            size = (.365 if rounded else .315, .212, height)
            rotation = (-6, sign * tilt, 0)
            place("Ear_" + side, shape, "Body", centre, size, rotation)
            place("InnerEar_" + side, shape, "Blush",
                  (centre[0], -.065, centre[2]), (.68 * size[0], .152, .69 * height), rotation)
        if form["horns"]:
            place("Horn_" + side, "horn", "Light", (.214 * sign, .032, .533),
                  (.168, .263, .419), (-7, sign * 13, 0))
    if form["crest"]:
        for i in range(3):
            place("Crest_" + str(i + 1), "tuft", "Accent", (0, -.197 + .217 * i, .52 - .036 * i),
                  (.21, .194, .318), (-21 - i * 13, 0, 0))


def _legs(form, add, breadth):
    # Move the ankle with the foot. Opposite limbs advance in pairs.
    spread = .136 if form["pose"] == "spread" else 0.
    stride = .144 if form["pose"] == "stride" else 0.
    for side, sign in _SIDES:
        for front, label in ((True, "Fore"), (False, "Hind")):
            name = label + "_" + side
            y = -.356 if front else .563
            x = sign * breadth * (.274 if front else .312)
            reach = stride * sign * (1 if front else -1)
            offset = sign * spread
            upper = .874 if front else .961
            rise = upper - .078
            depth = math.hypot(rise, offset)
            pitch = math.degrees(math.atan2(reach, depth))
            roll = math.degrees(math.atan2(-offset, rise))
            add("Leg_" + name, "limb", "Body", (x + offset / 2, y + reach / 2, upper - rise / 2),
                ((.33 if front else .414) * breadth, .354 if front else .501, math.hypot(depth, reach)),
                (pitch, roll, 0))
            add("Paw_" + name, "paw", "Light", (x + offset, y + reach - .053, .128),
                (.365 * breadth, .445, .256), (0, 0, sign * 9))


def _coat(form, add, breadth):
    for side, sign in _SIDES:
        if form["markings"] == "patches":
            for i, (y, z, width) in enumerate(((-.01, .857, .147), (.151, .752, .172), (.297, .86, .128))):
                x = math.sqrt(1 - ((y - .113) / .754)**2 - ((z - .716) / .46)**2)
                add("Spot_" + side + str(i + 1), "oval", "Cloth",
                    (sign * breadth * x * .443, y, z), (.107, width, width))
        elif form["markings"] == "stripes":
            for i in range(3):
                y = -.071 + i * .214
                x = math.sqrt(1 - ((y - .113) / .754)**2)
                add("Stripe_" + side + str(i + 1), "tuft", "Cloth",
                    (sign * breadth * x * .415, y, .87), (.141, .108, .456),
                    (167, -sign * 14, 0))


def _back(form, add, breadth):
    if form["wings"]:
        for side, sign in _SIDES:
            # Two swept primaries grow out from a shoulder covert.
            for i, (span, y, height) in enumerate(((1.035, .316, 1.31), (.927, .449, 1.187))):
                add("Wing_" + side + str(i + 1), "ear", "Cloth" if i == 0 else "Light",
                    (sign * (.278 * breadth + .382), y, height),
                    (.371, .179, span), (-22, sign * (51 + 17 * i), 0))
            add("Shoulder_" + side, "ear", "Body", (sign * (.278 * breadth + .18), .134, 1.155),
                (.44, .253, .551), (-16, sign * 40, 0))
    tail = form["tail"]
    if tail == "short":
        add("Tail", "oval", "Light", (0, .874, .964), (.327, .36, .347))
    elif tail in ("long", "plume"):
        width = .447 if tail == "plume" else .193
        add("Tail", "plume", "Body", (0, 1.072, 1.051), (width, width, 1.102), (-38, 0, 0))


def build_creature(form, add):
    """Send individually editable, named quadruped parts to the assembly builder."""
    breadth = {"slim": .86, "regular": 1., "stout": 1.18}[form["build"]]
    scale = form["head_scale"]

    def place(name, shape, material, centre, size, rotation=None):
        x, y, z = centre
        location = (scale * x, -.616 + scale * y, .939 + scale * (.423 + z))
        add(name, shape, material, location, tuple(scale * axis for axis in size), rotation)

    add("Body", "oval", "Body", (0, .113, .716), (.906 * breadth, 1.508, .92))
    add("Bib", "oval", "Light", (0, -.492, .644), (.608 * breadth, .544, .687))
    _legs(form, add, breadth)
    _coat(form, add, breadth)
    _back(form, add, breadth)
    if form["scarf"]:
        add("Scarf", "oval", "Accent", (0, -.429, .876), (.953 * breadth, .922, .232))
        add("Charm", "oval", "Metal", (0, -.833, .786), (.164, .079, .184))
    place("Head", "head", "Body", (0, 0, 0), (1.202, .979, 1.012))
    _eyes(form, place)
    _muzzle(form["snout"], place)
    _crown(form, place)


def creature_parents(names):
    """Name the creature builder's rigid links, including markings and wing roots."""
    links = {"Bib": "Body"}
    if "UpperBeak" in names:
        links.update(UpperBeak="Head", LowerBeak="Head")
    else:
        links.update(Muzzle_L="Head", Muzzle_R="Head", Nose="Head")
    if "Scarf" in names:
        links["Charm"] = "Scarf"
    if "Crest_1" in names:
        links.update({f"Crest_{i}": "Head" for i in range(1, 4)})
    for side, _ in _SIDES:
        for label in ("Fore_", "Hind_"):
            suffix = label + side
            links["Leg_" + suffix] = "Body"
            links["Paw_" + suffix] = "Leg_" + suffix
        links["Blush_" + side] = "Head"
        links["Catchlight_" + side] = "Pupil_" + side
        if "Ear_L" in names:
            links["InnerEar_" + side] = "Ear_" + side
        if "Shoulder_L" in names:
            links["Shoulder_" + side] = "Body"
            links["Wing_" + side + "1"] = "Shoulder_" + side
            links["Wing_" + side + "2"] = "Shoulder_" + side
        if "Spot_L1" in names or "Stripe_L1" in names:
            pattern = "Spot_" if "Spot_L1" in names else "Stripe_"
            links.update({f"{pattern}{side}{i}": "Body" for i in range(1, 4)})
    return links
