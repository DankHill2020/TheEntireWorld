#pragma once

#include <array>
#include <cstddef>
#include <span>
#include <string>
#include <string_view>

namespace tc::runtime {

using Sha256Digest = std::array<unsigned char, 32>;

[[nodiscard]] Sha256Digest hmac_sha256(std::string_view key, std::string_view payload);
[[nodiscard]] std::string digest_hex(const Sha256Digest& digest);
[[nodiscard]] bool secure_random_bytes(std::span<unsigned char> output) noexcept;

}  // namespace tc::runtime
