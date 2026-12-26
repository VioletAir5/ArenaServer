#include "room/RoomActor.h"

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <iostream>
#include <random>
#include <stdexcept>
#include <utility>
#include <vector>

using namespace service::room;
using Clock = std::chrono::steady_clock;

void check(bool condition)
{
    if (!condition)
        throw std::runtime_error("movement budget oracle mismatch");
}

int main()
{
    constexpr unsigned rooms = 100;
    constexpr unsigned controlsPerRoom = 1'000;
    constexpr unsigned maximumDelay = 6;
    constexpr unsigned rejectionCases = 10'000;
    const Member player{PlayerId{1}, SessionId{1}, 1};
    ActorConfig policy;
    policy.movementBurst = maximumDelay + 1;
    policy.historyTicks = 8;
    std::size_t applied = 0, retriedGaps = 0, falseRejects = 0;
    std::vector<long long> samples;
    for (unsigned id = 1; id <= rooms; ++id)
    {
        RoomActor actor(RoomId{id}, 1, policy);
        std::mt19937 jitter(id);
        std::uniform_int_distribution<unsigned> delay(0, maximumDelay);
        std::vector<std::vector<Input>> scheduled(controlsPerRoom + maximumDelay + 1);
        for (unsigned sequence = 1; sequence <= controlsPerRoom; ++sequence)
        {
            const auto delivered = sequence + delay(jitter);
            scheduled[delivered].push_back({player, sequence, 1, 0});
        }
        std::vector<Input> pending;
        for (unsigned tick = 1; tick < scheduled.size(); ++tick)
        {
            auto batch = std::move(scheduled[tick]);
            batch.insert(batch.end(), pending.begin(), pending.end());
            pending.clear();
            std::shuffle(batch.begin(), batch.end(), jitter);
            const auto start = Clock::now();
            const auto result = actor.step({player}, batch);
            const auto elapsed = std::chrono::duration_cast<std::chrono::nanoseconds>(
                Clock::now() - start
            ).count();
            if (!batch.empty())
                samples.push_back(elapsed);
            for (std::size_t index = 0; index < batch.size(); ++index)
            {
                switch (result.results.at(index))
                {
                case InputStatus::Applied:
                    ++applied;
                    break;
                case InputStatus::Gap:
                    ++retriedGaps;
                    pending.push_back(batch[index]);
                    break;
                default:
                    ++falseRejects;
                    pending.push_back(batch[index]);
                    break;
                }
            }
        }
        const auto committed = actor.snapshot();
        check(pending.empty());
        check(committed.players.front().sequence == controlsPerRoom);
        check(committed.players.front().x == controlsPerRoom);
        const auto replay = RoomActor::replay(actor.replayLog());
        check(replay && replay->snapshot == committed);
    }

    RoomActor strict(RoomId{1}, 1, policy);
    std::uint64_t seq = 1;
    std::size_t rejected = 0;
    for (unsigned sample = 0; sample < rejectionCases; ++sample, ++seq)
    {
        const auto direction = sample % 2 == 0 ? 1 : -1;
        const auto result = strict.step(
            {player}, {{player, seq + 1, direction, 0}, {player, seq, direction, 0}}
        );
        check(result.results.at(0) == InputStatus::MovementLimit);
        check(result.results.at(1) == InputStatus::Applied);
        check(result.snapshot.players.front().sequence == seq);
        check(result.snapshot.players.front().movementCredits == 0);
        ++rejected;
    }

    check(applied == rooms * controlsPerRoom && rejected == rejectionCases);
    std::sort(samples.begin(), samples.end());
    const auto p99 = samples.at((samples.size() * 99 + 99) / 100 - 1);
    check(falseRejects * 1000 < applied);
    check(p99 < 1'000'000);
    std::cout << "{\"speed_budget_rejected\":" << rejected
              << ",\"normal_controls\":" << applied
              << ",\"normal_false_rejects\":" << falseRejects
              << ",\"retriable_gap_attempts\":" << retriedGaps
              << ",\"logical_jitter_max_ms\":" << maximumDelay * 50
              << ",\"actor_batch_p99_ns\":" << p99
              << ",\"replayed_rooms\":" << rooms << "}\n";
}
