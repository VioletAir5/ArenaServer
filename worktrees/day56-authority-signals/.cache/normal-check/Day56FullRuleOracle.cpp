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
    policy.movementBurst = maximumDelay + ActorConfig::dashDistance;
    policy.historyTicks = 1100;
    policy.dashEnabled = true;
    std::size_t applied = 0, retriedGaps = 0, falseRejects = 0, acceptedDashes = 0;
    std::vector<long long> samples;
    for (unsigned id = 1; id <= rooms; ++id)
    {
        RoomActor actor(RoomId{id}, 1, policy);
        std::mt19937 jitter(id);
        std::uniform_int_distribution<unsigned> delay(0, maximumDelay);
        constexpr unsigned dashQuietTicks = maximumDelay + 2;
        std::vector<std::vector<Input>> scheduled(controlsPerRoom + maximumDelay +
                                                  ActorConfig::dashCapacity * dashQuietTicks + 1);
        unsigned reserve = 0;
        for (unsigned sequence = 1; sequence <= controlsPerRoom; ++sequence)
        {
            const bool dash = sequence == 100 || sequence == 400 || sequence == 700;
            if (dash)
                reserve += dashQuietTicks;
            const auto delivered = sequence + reserve + delay(jitter);
            scheduled[delivered].push_back({player, sequence, 1, 0, dash});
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
                    acceptedDashes += batch[index].dash;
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
        check(committed.players.front().x == controlsPerRoom + ActorConfig::dashCapacity);
        check(committed.players.front().dashUses == ActorConfig::dashCapacity);
        check(actor.replayLog().checkpoint.tick == 0);
        const auto replay = RoomActor::replay(actor.replayLog());
        check(replay && replay->snapshot == committed);
    }

    policy.historyTicks = 4;
    RoomActor strict(RoomId{1}, 1, policy);
    RoomActor ordered(RoomId{2}, 1, policy);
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
        const auto sequence = ordered.step(
            {player}, {{player, seq + 2, direction, 0}, {player, seq, direction, 0}}
        );
        check(sequence.results.at(0) == InputStatus::Gap);
        check(sequence.results.at(1) == InputStatus::Applied);
        check(sequence.snapshot.players.front().sequence == seq);
        ++rejected;
    }

    std::size_t cooldownRejected = 0, depletedRejected = 0;
    constexpr unsigned repetitions = 10;
    static_assert(repetitions < ActorConfig::dashCooldownTicks);
    for (unsigned id = 1; id <= rejectionCases / repetitions; ++id)
    {
        RoomActor actor(RoomId{id}, 1, policy);
        actor.step({player}, {});
        const auto first = actor.step({player}, {{player, 1, 1, 0, true}});
        check(first.results.front() == InputStatus::Applied);
        for (unsigned n = 0; n < repetitions; ++n)
        {
            const auto attempt = actor.step({player}, {{player, 2, 1, 0, true}});
            check(attempt.results.front() == InputStatus::DashCooldown);
            check(attempt.snapshot.players.front() == first.snapshot.players.front());
            ++cooldownRejected;
        }
        auto committed = first;
        for (unsigned sequence = 2; sequence <= ActorConfig::dashCapacity; ++sequence)
        {
            const auto expiry = committed.snapshot.tick + ActorConfig::dashCooldownTicks;
            for (auto tick = actor.snapshot().tick + 1; tick < expiry; ++tick)
                actor.step({player}, {});
            committed = actor.step({player}, {{player, sequence, 1, 0, true}});
            check(committed.results.front() == InputStatus::Applied);
            check(committed.snapshot.players.front().dashUses == sequence);
        }
        for (unsigned n = 0; n < repetitions; ++n)
        {
            const auto attempt = actor.step({player}, {{player, ActorConfig::dashCapacity + 1, 1, 0, true}});
            check(attempt.results.front() == InputStatus::DashDepleted);
            check(attempt.snapshot.players.front() == committed.snapshot.players.front());
            ++depletedRejected;
        }
    }

    check(applied == rooms * controlsPerRoom && rejected == rejectionCases);
    check(cooldownRejected == rejectionCases && depletedRejected == rejectionCases);
    check(acceptedDashes == rooms * ActorConfig::dashCapacity);
    std::sort(samples.begin(), samples.end());
    const auto p99 = samples.at((samples.size() * 99 + 99) / 100 - 1);
    check(falseRejects * 1000 < applied);
    check(p99 < 1'000'000);
    std::cout << "{\"speed_budget_rejected\":" << rejected
              << ",\"sequence_gap_rejected\":" << rejected
              << ",\"cooldown_rejected\":" << cooldownRejected
              << ",\"depleted_rejected\":" << depletedRejected
              << ",\"normal_accepted_dashes\":" << acceptedDashes
              << ",\"normal_controls\":" << applied
              << ",\"normal_false_rejects\":" << falseRejects
              << ",\"retriable_gap_attempts\":" << retriedGaps
              << ",\"logical_jitter_max_ms\":" << maximumDelay * 50
              << ",\"actor_batch_p99_ns\":" << p99
              << ",\"replayed_rooms\":" << rooms << "}\n";
}
