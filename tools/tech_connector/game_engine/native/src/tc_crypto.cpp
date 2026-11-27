#include "tc_crypto.h"

#include <algorithm>
#include <array>
#include <bit>
#include <cstdint>
#include <cstring>

#if defined(_WIN32)
#include <windows.h>
#include <bcrypt.h>
#else
#include <cerrno>
#include <fcntl.h>
#include <unistd.h>
#endif

namespace tc::runtime {
namespace {

constexpr std::array<std::uint32_t, 64> round_constants{
    0x428a2f98U, 0x71374491U, 0xb5c0fbcfU, 0xe9b5dba5U, 0x3956c25bU, 0x59f111f1U,
    0x923f82a4U, 0xab1c5ed5U, 0xd807aa98U, 0x12835b01U, 0x243185beU, 0x550c7dc3U,
    0x72be5d74U, 0x80deb1feU, 0x9bdc06a7U, 0xc19bf174U, 0xe49b69c1U, 0xefbe4786U,
    0x0fc19dc6U, 0x240ca1ccU, 0x2de92c6fU, 0x4a7484aaU, 0x5cb0a9dcU, 0x76f988daU,
    0x983e5152U, 0xa831c66dU, 0xb00327c8U, 0xbf597fc7U, 0xc6e00bf3U, 0xd5a79147U,
    0x06ca6351U, 0x14292967U, 0x27b70a85U, 0x2e1b2138U, 0x4d2c6dfcU, 0x53380d13U,
    0x650a7354U, 0x766a0abbU, 0x81c2c92eU, 0x92722c85U, 0xa2bfe8a1U, 0xa81a664bU,
    0xc24b8b70U, 0xc76c51a3U, 0xd192e819U, 0xd6990624U, 0xf40e3585U, 0x106aa070U,
    0x19a4c116U, 0x1e376c08U, 0x2748774cU, 0x34b0bcb5U, 0x391c0cb3U, 0x4ed8aa4aU,
    0x5b9cca4fU, 0x682e6ff3U, 0x748f82eeU, 0x78a5636fU, 0x84c87814U, 0x8cc70208U,
    0x90befffaU, 0xa4506cebU, 0xbef9a3f7U, 0xc67178f2U,
};

class Sha256 final {
public:
    void update(std::span<const unsigned char> input) {
        original_bytes_ += input.size();
        for (const auto value : input) {
            block_[block_size_++] = value;
            if (block_size_ == block_.size()) {
                transform();
                block_size_ = 0U;
            }
        }
    }

    [[nodiscard]] Sha256Digest finish() {
        const std::uint64_t original_bits = static_cast<std::uint64_t>(original_bytes_) * 8U;
        block_[block_size_++] = 0x80U;
        if (block_size_ > 56U) {
            std::fill(block_.begin() + static_cast<std::ptrdiff_t>(block_size_), block_.end(),
                      static_cast<unsigned char>(0));
            transform();
            block_size_ = 0U;
        }
        std::fill(block_.begin() + static_cast<std::ptrdiff_t>(block_size_), block_.begin() + 56,
                  static_cast<unsigned char>(0));
        for (std::size_t index = 0U; index < 8U; ++index)
            block_[63U - index] = static_cast<unsigned char>(original_bits >> (index * 8U));
        transform();
        Sha256Digest digest{};
        for (std::size_t word = 0U; word < state_.size(); ++word) {
            digest[word * 4U] = static_cast<unsigned char>(state_[word] >> 24U);
            digest[word * 4U + 1U] = static_cast<unsigned char>(state_[word] >> 16U);
            digest[word * 4U + 2U] = static_cast<unsigned char>(state_[word] >> 8U);
            digest[word * 4U + 3U] = static_cast<unsigned char>(state_[word]);
        }
        return digest;
    }

private:
    void transform() {
        std::array<std::uint32_t, 64> schedule{};
        for (std::size_t index = 0U; index < 16U; ++index) {
            const std::size_t offset = index * 4U;
            schedule[index] = (static_cast<std::uint32_t>(block_[offset]) << 24U) |
                (static_cast<std::uint32_t>(block_[offset + 1U]) << 16U) |
                (static_cast<std::uint32_t>(block_[offset + 2U]) << 8U) |
                static_cast<std::uint32_t>(block_[offset + 3U]);
        }
        for (std::size_t index = 16U; index < schedule.size(); ++index) {
            const auto s0 = std::rotr(schedule[index - 15U], 7) ^
                std::rotr(schedule[index - 15U], 18) ^ (schedule[index - 15U] >> 3U);
            const auto s1 = std::rotr(schedule[index - 2U], 17) ^
                std::rotr(schedule[index - 2U], 19) ^ (schedule[index - 2U] >> 10U);
            schedule[index] = schedule[index - 16U] + s0 + schedule[index - 7U] + s1;
        }
        auto a = state_[0]; auto b = state_[1]; auto c = state_[2]; auto d = state_[3];
        auto e = state_[4]; auto f = state_[5]; auto g = state_[6]; auto h = state_[7];
        for (std::size_t index = 0U; index < schedule.size(); ++index) {
            const auto upper = std::rotr(e, 6) ^ std::rotr(e, 11) ^ std::rotr(e, 25);
            const auto choice = (e & f) ^ (~e & g);
            const auto first = h + upper + choice + round_constants[index] + schedule[index];
            const auto lower = std::rotr(a, 2) ^ std::rotr(a, 13) ^ std::rotr(a, 22);
            const auto majority = (a & b) ^ (a & c) ^ (b & c);
            const auto second = lower + majority;
            h = g; g = f; f = e; e = d + first; d = c; c = b; b = a; a = first + second;
        }
        state_[0] += a; state_[1] += b; state_[2] += c; state_[3] += d;
        state_[4] += e; state_[5] += f; state_[6] += g; state_[7] += h;
    }

    std::array<std::uint32_t, 8> state_{
        0x6a09e667U, 0xbb67ae85U, 0x3c6ef372U, 0xa54ff53aU,
        0x510e527fU, 0x9b05688cU, 0x1f83d9abU, 0x5be0cd19U,
    };
    std::array<unsigned char, 64> block_{};
    std::size_t block_size_{0U};
    std::size_t original_bytes_{0U};
};

Sha256Digest sha256(std::span<const unsigned char> input) {
    Sha256 hash;
    hash.update(input);
    return hash.finish();
}

std::span<const unsigned char> bytes(std::string_view value) {
    return {reinterpret_cast<const unsigned char*>(value.data()), value.size()};
}

}  // namespace

Sha256Digest hmac_sha256(std::string_view key, std::string_view payload) {
    std::array<unsigned char, 64> key_block{};
    if (key.size() > key_block.size()) {
        const auto digest = sha256(bytes(key));
        std::copy(digest.begin(), digest.end(), key_block.begin());
    } else {
        std::memcpy(key_block.data(), key.data(), key.size());
    }
    std::array<unsigned char, 64> inner_pad{};
    std::array<unsigned char, 64> outer_pad{};
    for (std::size_t index = 0U; index < key_block.size(); ++index) {
        inner_pad[index] = static_cast<unsigned char>(key_block[index] ^ 0x36U);
        outer_pad[index] = static_cast<unsigned char>(key_block[index] ^ 0x5cU);
    }
    Sha256 inner;
    inner.update(inner_pad);
    inner.update(bytes(payload));
    const auto inner_digest = inner.finish();
    Sha256 outer;
    outer.update(outer_pad);
    outer.update(inner_digest);
    return outer.finish();
}

std::string digest_hex(const Sha256Digest& digest) {
    constexpr char digits[] = "0123456789abcdef";
    std::string value(digest.size() * 2U, '0');
    for (std::size_t index = 0U; index < digest.size(); ++index) {
        value[index * 2U] = digits[digest[index] >> 4U];
        value[index * 2U + 1U] = digits[digest[index] & 0x0fU];
    }
    return value;
}

bool secure_random_bytes(std::span<unsigned char> output) noexcept {
    if (output.empty()) return true;
#if defined(_WIN32)
    return BCryptGenRandom(nullptr, output.data(), static_cast<ULONG>(output.size()),
                           BCRYPT_USE_SYSTEM_PREFERRED_RNG) >= 0;
#else
    const int descriptor = open("/dev/urandom", O_RDONLY | O_CLOEXEC);
    if (descriptor < 0) return false;
    std::size_t offset = 0U;
    while (offset < output.size()) {
        const auto count = read(descriptor, output.data() + offset, output.size() - offset);
        if (count > 0) {
            offset += static_cast<std::size_t>(count);
            continue;
        }
        if (count < 0 && errno == EINTR) continue;
        close(descriptor);
        return false;
    }
    close(descriptor);
    return true;
#endif
}

}  // namespace tc::runtime
