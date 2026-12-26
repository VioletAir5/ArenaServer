#include "room/RoomActor.h"
#include "room/ControlShape.h"

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <iostream>
#include <random>
#include <stdexcept>
#include <vector>

using namespace service::room;
using Clock = std::chrono::steady_clock;

namespace
{
void require(bool condition, const char* text)
{
    if (!condition)
        throw std::runtime_error(text);
}

std::uint64_t p99(std::vector<std::uint64_t> samples)
{
    const auto index = (99 * samples.size() + 99) / 100 - 1;
    std::nth_element(samples.begin(), samples.begin() + index, samples.end());
    return samples[index];
}

std::size_t rejected()
{
    const Member player{PlayerId{1}, SessionId{4}, 1};
    RoomActor actor(RoomId{1}, 1);
    std::size_t total = 0;
    for (std::uint64_t base = 0; base < 10'000; base += 100)
    {
        std::vector<Input> excessive, missing;
        for (std::uint64_t item = 0; item < 100; ++item)
        {
            const auto sequence = base + item + 2;
            const auto step = static_cast<std::int32_t>(sequence + 1);
            excessive.push_back({player, sequence, step, -step});
            missing.push_back({player, sequence, 1, 0});
        }
        auto speed = actor.step({player}, std::move(excessive));
        auto order = actor.step({player}, std::move(missing));
        require(std::all_of(speed.results.begin(), speed.results.end(),
                            [](auto result) { return result == InputStatus::Invalid; }),
                "an out-of-bounds direction was applied");
        require(std::all_of(order.results.begin(), order.results.end(),
                            [](auto result) { return result == InputStatus::Gap; }),
                "a future sequence bypassed its predecessor");
        total += speed.results.size() + order.results.size();
    }
    require(actor.snapshot().players.at(0).sequence == 0, "a rejection advanced the sequence");
    return total;
}

void legalBatches(std::size_t& accepted, std::size_t& batches, std::uint64_t& batchP99)
{
    std::mt19937 generator(5601);
    const Member player{PlayerId{1}, SessionId{4}, 1};
    RoomActor actor(RoomId{2}, 1);
    std::uint64_t next = 1;
    std::vector<std::uint64_t> elapsed;
    while (next <= 100'000)
    {
        const auto count = std::min<std::uint64_t>(1 + generator() % 32, 100'001 - next);
        std::vector<Input> controls;
        controls.reserve(count);
        for (std::uint64_t item = 0; item < count; ++item)
        {
            const auto step = static_cast<int>(generator() % 3) - 1;
            controls.push_back({player, next++, step, 0});
        }
        // Replay a delayed batch in shuffled arrival order at the cutoff.
        std::shuffle(controls.begin(), controls.end(), generator);
        const auto start = Clock::now();
        const auto result = actor.step({player}, std::move(controls));
        const auto end = Clock::now();
        elapsed.push_back(std::chrono::duration_cast<std::chrono::nanoseconds>(end - start).count());
        require(std::all_of(result.results.begin(), result.results.end(),
                            [](auto status) { return status == InputStatus::Applied; }),
                "a valid delayed control was lost");
        accepted += result.results.size();
    }
    const auto final = actor.snapshot();
    require(accepted == 100'000 && final.players.at(0).sequence == 100'000,
            "delayed fixture did not complete every input");
    const auto replay = RoomActor::replay(actor.replayLog());
    require(replay && replay->snapshot == final, "rolling replay failed to reproduce the final tick");
    batches = elapsed.size();
    batchP99 = p99(std::move(elapsed));
}
} // namespace

int main()
{
    const auto invalid = rejected();
    std::size_t normal{0}, batches{0};
    std::uint64_t batchP99{0};
    legalBatches(normal, batches, batchP99);
    require(invalid == 20'000 && batchP99 < 1'000'000, "unexpected normal acceptance metrics");
    std::cout << "{\"direction_bounds_rejected\":10000,\"sequence_gaps\":10000,\"normal_controls\":"
              << normal << ",\"normal_rejected\":0,\"batches\":" << batches
              << ",\"actor_batch_p99_ns\":" << batchP99
              << ",\"retained_replay_exact\":true,\"scope\":\"offline_room_actor\"}\n";
}
