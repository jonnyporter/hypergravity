// Private child process. Keep the model warm, never retain the previous turn.
// stdin and stdout carry length-prefixed frames. No files of recorded audio.
#include "whisper.h"
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstdint>
#include <string>
#include <vector>

static bool reply(const std::string &text) {
    if (text.size() > 16384) return false;
    uint32_t length = static_cast<uint32_t>(text.size());
    return fwrite(&length, sizeof(length), 1, stdout) == 1 &&
        fwrite(text.data(), 1, length, stdout) == length && fflush(stdout) == 0;
}

static int listen(whisper_context *ctx, const char *language) {
    auto options = whisper_full_default_params(WHISPER_SAMPLING_GREEDY);
    options.n_threads = 4;
    options.no_context = true;
    options.no_timestamps = true;
    options.single_segment = true;
    options.suppress_nst = true;
    options.print_progress = options.print_timestamps = options.print_realtime = false;
    options.temperature_inc = 0;
    options.language = language;
    // Only explicitly supplied names, kept off the process command line.
    uint32_t size = 0;
    if (fread(&size, sizeof(size), 1, stdin) != 1 || size > 2048) return 2;
    std::string names(size, ' ');
    if (fread(names.data(), 1, size, stdin) != size) return 2;
    options.initial_prompt = names.empty() ? nullptr : names.c_str();
    if (!reply("ready")) return 1;

    for (;;) {
        uint32_t count = 0;
        if (fread(&count, sizeof(count), 1, stdin) != 1) return feof(stdin) ? 0 : 1;
        if (count == 0 || count > WHISPER_SAMPLE_RATE * 30) return 2;
        std::vector<float> samples(std::max<uint32_t>(count, WHISPER_SAMPLE_RATE * 2), 0);
        if (fread(samples.data(), sizeof(float), count, stdin) != count) return 2;
        float peak = 0;
        for (float s : samples) {
            if (!std::isfinite(s)) return 2;
            peak = std::max(peak, std::abs(s));
        }
        std::string words;
        if (peak > 0.018f) {
            const float gain = std::min(8.0f, 0.85f / peak);
            for (float &s : samples) s *= gain;
            if (whisper_full(ctx, options, samples.data(), static_cast<int>(samples.size()))) return 3;
            for (int i = 0; i < whisper_full_n_segments(ctx); i++) {
                if (whisper_full_get_segment_no_speech_prob(ctx, i) < 0.6f)
                    words += whisper_full_get_segment_text(ctx, i);
            }
        }
        if (!reply(words)) return 1;
    }
}

int main(int argc, char **argv) {
    if (argc != 3 || whisper_lang_id(argv[2]) < 0) return 2;
    auto config = whisper_context_default_params();
    auto *ctx = whisper_init_from_file_with_params(argv[1], config);
    if (!ctx) return 3;
    const int result = listen(ctx, argv[2]);
    whisper_free(ctx);
    return result;
}
