#include "tc_crypto.h"

#include <algorithm>
#include <array>
#include <cassert>
#include <iostream>
#include <string>

int main() {
    const std::string key(20U, static_cast<char>(0x0b));
    const auto digest = tc::runtime::hmac_sha256(key, "Hi There");
    assert(tc::runtime::digest_hex(digest) ==
           "b0344c61d8db38535ca8afceaf0bf12b881dc200c9833da726e9376c2e32cff7");

    std::array<unsigned char, 32> first{};
    std::array<unsigned char, 32> second{};
    assert(tc::runtime::secure_random_bytes(first));
    assert(tc::runtime::secure_random_bytes(second));
    assert(std::any_of(first.begin(), first.end(), [](unsigned char value) { return value != 0U; }));
    assert(first != second);
    std::cout << "tc_crypto_tests passed\n";
    return 0;
}
