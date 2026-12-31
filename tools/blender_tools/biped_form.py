"""Construct editable, dressed bipeds from shared figure proportions and poses."""

from __future__ import annotations

import math

__all__ = ("build_biped", "biped_parents", "limb_overlap")

_SIDES = ((1, "_L"), (-1, "_R"))  # Character's left is +X when facing -Y.


def limb_overlap(name):
    """Extra length shared by the mesh builder and the joint placement tool."""
    return {"Sleeve": .153, "Cuff": .076, "Leg": .098}[name.rsplit("_", 1)[0]]


def _between(add, name, material, start, end, diameter):
    """Align a soft segment with two joint centers. Its broader end is at start."""
    dx, dy, dz = (a - b for a, b in zip(start, end))
    pitch = math.degrees(math.atan2(-dy, math.hypot(dx, dz)))
    roll = math.degrees(math.atan2(dx, dz))
    center = tuple((a + b) * .5 for a, b in zip(start, end))
    add(name, "limb", material, center,
        (diameter, diameter, math.dist(start, end) + limb_overlap(name)), (pitch, roll, 0))


def _portrait(form, add):
    # Keep features relative to the chin so changing head size does not open
    # a gap above the collar. Only the eye assemblies use the separate eye scale.
    scale = form["head_scale"]
    center = 1.105 + .37 * scale

    def head_part(name, shape, material, offset, size, rotation=None):
        x, y, z = (coordinate * scale for coordinate in offset)
        add(name, shape, material, (x, y - .024, z + center),
            tuple(span * scale for span in size), rotation)

    head_part("Head", "head", "Body", (0, 0, 0), (.84, .69, .74))
    size = form["eye_scale"]
    for side, suffix in _SIDES:
        # Offset successive lenses along the cheek normal. Slightly convergent
        # irises keep the gaze centered and both reflections face the key light.
        rotation = (-4, 0, side * 17)
        x = side * .177
        head_part("Eye" + suffix, "oval", "Eye", (x, -.307, -.040),
                  (.160 * size, .085, .193 * size), rotation)
        head_part("Iris" + suffix, "oval", "Iris", (x + side * .007, -.336, -.049),
                  (.123 * size, .058, .151 * size), rotation)
        head_part("Pupil" + suffix, "oval", "Eye", (x + side * .009, -.354, -.037),
                  (.091 * size, .047, .122 * size), rotation)
        head_part("Glint" + suffix, "oval", "Shine",
                  (x + side * .009 - .019 * size, -.371 - side * .005, -.037 + .029 * size),
                  (.035 * size, .026, .036 * size), rotation)
        head_part("Brow" + suffix, "oval", "Hair", (x, -.301, .088 + (size - 1) * .089),
                  (.117, .047, .026), (0, side * 9, side * 18))
        head_part("Cheek" + suffix, "oval", "Blush", (.255 * side, -.235, -.135),
                  (.109, .054, .048), (-19, 0, side * 33))
        head_part("Smile" + suffix, "oval", "Dark", (.033 * side, -.291, -.193),
                  (.088, .041, .020), (-25, -side * 14, side * 5))

        ears = form["ears"]
        if ears == "round":
            head_part("Ear" + suffix, "oval", "Body", (side * .403, -.015, -.047),
                      (.145, .134, .187), (0, side * 8, 0))
        elif ears == "pointed":
            head_part("Ear" + suffix, "ear", "Body", (side * .480, .01, .031),
                      (.166, .131, .304), (-8, side * 54, side * 9))
        elif ears == "long":
            head_part("Ear" + suffix, "ear", "Body", (side * .240, .008, .479),
                      (.201, .138, .512), (-6, side * 16, side * 6))
        if form["horns"]:
            spread = .136 if ears == "long" else .274
            head_part("Horn" + suffix, "horn", "Light", (side * spread, -.042, .375),
                      (.142, .196, .306), (-7, side * 15, 0))

    head_part("Nose", "oval", "Body", (0, -.326, -.112), (.080, .083, .064))
    hair = form["hair"]
    if hair != "bald":
        bob = hair == "bob"
        head_part("Hair", "head", "Hair", (0, .096, .067 if bob else .160),
                  (.924, .687, .780 if bob else .560))
        if hair == "crest":
            for i, (y, z) in enumerate(((-.145, .441), (.024, .486), (.188, .419))):
                head_part(f"Crest_{i}", "tuft", "Hair", (0, y, z),
                          (.173, .273, .362), (-32, 0, 0))
        else:
            # Roots meet the crown. The overlapping tips sweep across the forehead.
            for i, (x, y, z, roll) in enumerate(((-.24, -.192, .242, 201),
                                                (-.008, -.238, .284, 226),
                                                (.248, -.183, .246, 159))):
                head_part(f"Fringe_{i}", "tuft", "Hair", (x, y, z),
                          (.246, .230, .378), (20, roll, 0))
            if bob:
                for side, suffix in _SIDES:
                    head_part("Lock" + suffix, "limb", "Hair", (.387 * side, -.063, .007),
                              (.150, .303, .556), (0, -side * 4, 0))


def _costume(form, add, breadth):
    width, depth = .508 * breadth, .367 * breadth
    add("Body", "tunic", "Cloth", (0, 0, .844), (width, depth, .614))
    add("Belt", "oval", "Dark", (0, 0, .786), (.850 * width, .858 * depth, .126))
    add("Buckle", "box", "Metal", (0, -.425 * depth, .786), (.089, .029, .089), (0, 45, 0))
    outfit = form["outfit"]
    if outfit == "armor":
        add("Breastplate", "head", "Metal", (0, -.104 * breadth, .978),
            (.480 * breadth, .245 * breadth, .277))
    elif outfit == "jacket":
        for side, suffix in _SIDES:
            add("Lapel" + suffix, "oval", "Light", (side * .076 * breadth, -.153 * breadth, .980),
                (.085, .067, .239), (0, side * 33, side * 12))
    scarf = form["scarf"]
    add("Scarf" if scarf else "Collar", "oval", "Accent" if scarf else "Light",
        (0, -.012, 1.111), (.525 * breadth, .436 * breadth, .198 if scarf else .130))
    if scarf:
        add("ScarfEnd", "tuft", "Accent", (.162 * breadth, -.196 * breadth, .986),
            (.153, .108, .307), (12, 153, 0))
        add("Knot", "oval", "Accent", (.110 * breadth, -.197 * breadth, 1.084),
            (.146, .132, .120))


def _limbs(form, add, breadth):
    spread = form["pose"] == "spread"
    stride = form["pose"] == "stride"
    armored = form["outfit"] == "armor"
    for side, suffix in _SIDES:
        leg_x = side * .136 * breadth
        leg_y = .139 * side if stride else 0
        hip = (leg_x * .78, 0, .630)
        ankle = (leg_x, leg_y, .153)
        _between(add, "Leg" + suffix, "Cloth", hip, ankle, .175 * breadth)
        add("Boot" + suffix, "paw", "Dark", (leg_x, leg_y - .041, .103),
            (.230 * breadth, .341, .206), (0, 0, side * 7))
        add("BootTop" + suffix, "limb", "Dark", (leg_x, leg_y * .85, .225),
            (.191 * breadth, .198 * breadth, .204), (side * 16 if stride else 0, 0, 0))

        shoulder = (side * .221 * breadth, 0, 1.008)
        if spread:
            elbow = (side * (.221 * breadth + .24), -.011, .975)
            wrist = (side * (.221 * breadth + .441), -.046, .918)
        else:
            swing = -.157 * side if stride else 0
            elbow = (side * (.221 * breadth + .090), swing * .46, .795)
            wrist = (side * (.221 * breadth + .127), -.095 + swing, .595 if stride else .575)
        _between(add, "Sleeve" + suffix, "Cloth", shoulder, elbow, .183 * breadth)
        _between(add, "Cuff" + suffix, "Metal" if armored else "Accent",
                 elbow, wrist, .149 * breadth)
        if armored:
            add("Pauldron" + suffix, "head", "Metal", shoulder,
                (.254 * breadth, .266 * breadth, .177), (0, side * 16, 0))
        x, y, z = wrist
        x += .048 * side if spread else 0
        z -= .018 if spread else .058
        add("Hand" + suffix, "oval", "Body", (x, y, z), (.160, .153, .172))
        add("Thumb" + suffix, "oval", "Body", (x - .032 * side, y - .061, z + .013),
            (.076, .082, .103), (15, side * 18, 0))


def _back(form, add, breadth):
    if form["wings"]:
        for side, suffix in _SIDES:
            add("Wing" + suffix, "ear", "Light", (.431 * side, .240, 1.030),
                (.326, .164, .777), (-22, side * 56, side * 8))
            add("Feathers" + suffix, "ear", "Accent", (.391 * side, .289, .895),
                (.242, .160, .606), (-16, side * 84, side * 10))
    tail = form["tail"]
    if tail == "short":
        add("Tail", "oval", "Light", (0, .186 * breadth, .612), (.247, .240, .247))
    elif tail in ("plume", "long"):
        girth = .251 if tail == "plume" else .116
        add("Tail", "plume", "Hair", (0, .398, .637), (girth, .336, .680), (-81, 0, 0))


def build_biped(form, add):
    """Emit a static, clothed figure. Keep the pose and editable names independent of finish."""
    breadth = {"slim": .88, "regular": 1., "stout": 1.19}[form["build"]]
    _costume(form, add, breadth)
    _limbs(form, add, breadth)
    _portrait(form, add)
    _back(form, add, breadth)


def biped_parents(names):
    """Name the biped builder's rigid links, keeping accessories off the limb chain."""
    links = {"Belt": "Body", "Buckle": "Belt", "Nose": "Head"}
    if "Scarf" in names:
        links.update(ScarfEnd="Knot", Knot="Scarf")
    else:
        links["Collar"] = "Body"
    if "Breastplate" in names:
        links["Breastplate"] = "Body"
    if "Hair" in names:
        links["Hair"] = "Head"
        style = "Crest" if "Crest_0" in names else "Fringe"
        links.update({f"{style}_{i}": "Hair" for i in range(3)})
    for _, suffix in _SIDES:
        links.update({
            "Leg" + suffix: "Body",
            "Boot" + suffix: "Leg" + suffix,
            "BootTop" + suffix: "Leg" + suffix,
            "Sleeve" + suffix: "Body",
            "Cuff" + suffix: "Sleeve" + suffix,
            "Hand" + suffix: "Cuff" + suffix,
            "Thumb" + suffix: "Hand" + suffix,
            "Glint" + suffix: "Pupil" + suffix,
            "Cheek" + suffix: "Head",
            "Smile" + suffix: "Head",
        })
        if "Breastplate" in names:
            links["Pauldron" + suffix] = "Sleeve" + suffix
        elif "Lapel_L" in names:
            links["Lapel" + suffix] = "Body"
        if "Fringe_0" in names and "Lock_L" in names:
            links["Lock" + suffix] = "Hair"
        if "Wing_L" in names:
            links["Wing" + suffix] = "Body"
            links["Feathers" + suffix] = "Wing" + suffix
    return links
