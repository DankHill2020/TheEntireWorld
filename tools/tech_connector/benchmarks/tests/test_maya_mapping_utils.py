from maya_tools.Rigging.mapping_utils import (
    merge_missing_mapping_values,
    overlay_authored_mapping_values,
)


def test_merge_missing_mapping_values_preserves_authored_body_slots():
    authored = {
        "Hips": {"joint": "custom_hips", "label": "Hips"},
        "Head": {"joint": ""},
    }
    detected = {
        "Hips": {"joint": "pelvis", "label": "Hips"},
        "Head": {"joint": "head"},
        "LeftHand": {"joint": "l_hand"},
    }

    merged = merge_missing_mapping_values(authored, detected)

    assert merged["Hips"]["joint"] == "custom_hips"
    assert merged["Head"]["joint"] == "head"
    assert merged["LeftHand"]["joint"] == "l_hand"


def test_merge_missing_mapping_values_completes_nested_face_lists():
    authored = {
        "TongueChain": {"joints": []},
        "Jaw": {"joint": "artist_jaw"},
    }
    detected = {
        "TongueChain": {"joints": ["tongue_1", "tongue_2"]},
        "Jaw": {"joint": "jaw"},
    }

    merged = merge_missing_mapping_values(authored, detected)

    assert merged["TongueChain"]["joints"] == ["tongue_1", "tongue_2"]
    assert merged["Jaw"]["joint"] == "artist_jaw"


def test_merge_missing_mapping_values_does_not_mutate_inputs():
    authored = {"Head": {"joint": ""}}
    detected = {"Head": {"joint": "head"}}

    merged = merge_missing_mapping_values(authored, detected)
    merged["Head"]["joint"] = "changed"

    assert authored["Head"]["joint"] == ""
    assert detected["Head"]["joint"] == "head"


def test_overlay_authored_mapping_values_mutates_detected_map_in_place():
    detected = {
        "Hips": {"joint": "pelvis"},
        "Head": {"joint": "head"},
    }
    original_identity = id(detected)

    result = overlay_authored_mapping_values(
        detected,
        {"Hips": {"joint": "custom_hips"}, "Head": {"joint": ""}},
    )

    assert id(result) == original_identity
    assert result["Hips"]["joint"] == "custom_hips"
    assert result["Head"]["joint"] == "head"
