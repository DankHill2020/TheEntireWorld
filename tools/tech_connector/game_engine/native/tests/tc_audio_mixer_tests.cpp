#include "tc_audio_mixer.h"

#include <cassert>
#include <filesystem>
#include <fstream>
#include <string>

int main() {
    using tc::runtime::AudioMixer;
    using tc::runtime::validate_wave_asset;

    std::string error;
    const auto missing = std::filesystem::temp_directory_path() /
        "tech_connector_missing_audio_qualification.wav";
    std::filesystem::remove(missing);
    assert(!validate_wave_asset(missing, error));
    assert(!error.empty());

    const auto malformed = std::filesystem::temp_directory_path() /
        "tech_connector_malformed_audio_qualification.wav";
    {
        std::ofstream stream(malformed, std::ios::binary | std::ios::trunc);
        stream.write("not-wave", 8);
    }
    error.clear();
    assert(!validate_wave_asset(malformed, error));
    assert(!error.empty());
    std::filesystem::remove(malformed);

    AudioMixer mixer;
    assert(!mixer.muted());
    assert(!mixer.suspended());
    assert(mixer.active_voices() == 0);
    assert(mixer.active_samples_played() == 0);
    assert(mixer.take_completions().empty());
    mixer.request_output_restart();
    mixer.update();
    mixer.stop_all();
    assert(mixer.active_voices() == 0);
    return 0;
}
