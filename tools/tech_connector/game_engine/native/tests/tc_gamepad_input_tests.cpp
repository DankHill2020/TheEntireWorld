#include "tc_gamepad_input.h"

#include <cassert>
#include <cmath>
#include <string>

namespace {

bool close(float left, float right) {
    return std::fabs(left - right) <= 1.0e-4F;
}

}  // namespace

int main() {
    using namespace tc::runtime;

    GamepadBindings bindings{};
    assert(valid_gamepad_bindings(bindings));
    const std::string encoded = encode_gamepad_profile(bindings);
    assert(!encoded.empty());

    GamepadBindings decoded{};
    assert(decode_gamepad_profile(encoded, decoded));
    assert(decoded.jump == bindings.jump);
    assert(decoded.ui_cancel == bindings.ui_cancel);
    assert(!decode_gamepad_profile(encoded + "tampered", decoded));

    assert(try_rebind_gamepad(bindings, "jump", gamepad_face_north));
    assert(bindings.jump == gamepad_face_north);
    assert(!try_rebind_gamepad(bindings, "jump", gamepad_menu));
    assert(!try_rebind_gamepad(bindings, "missing", gamepad_face_south));

    GamepadSnapshot snapshot{};
    snapshot.connected = true;
    snapshot.left_x = 32767;
    snapshot.left_y = 0;
    snapshot.right_x = 0;
    snapshot.right_y = -32767;
    snapshot.left_trigger = 255;
    snapshot.right_trigger = 255;
    snapshot.buttons = static_cast<std::uint16_t>(
        gamepad_face_north | gamepad_dpad_up | gamepad_left_shoulder
    );
    const GamepadActions actions = map_gamepad(snapshot, bindings);
    assert(actions.connected);
    assert(close(actions.move_x, 1.0F));
    assert(close(actions.move_y, 1.0F));
    assert(close(actions.aim_x, 0.0F));
    assert(close(actions.aim_y, -1.0F));
    assert(close(actions.left_trigger, 1.0F));
    assert(close(actions.right_trigger, 1.0F));
    assert(actions.jump);
    assert(actions.primary_action);
    assert(actions.secondary_action);
    assert(actions.dpad_up);
    assert(actions.face_north);
    assert(actions.left_shoulder);

    assert(!map_gamepad(GamepadSnapshot{}).connected);
    return 0;
}
