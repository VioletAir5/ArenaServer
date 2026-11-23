#include <sys/resource.h>

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <vector>

#include "room/Aoi.h"

namespace
{
using namespace service::room;
using Clock = std::chrono::steady_clock;

constexpr std::size_t entities = 10000;
constexpr std::uint32_t radius = 65;
constexpr std::size_t budget = 50000;

std::int64_t nanos(Clock::time_point start)
{
    return std::chrono::duration_cast<std::chrono::nanoseconds>(
               Clock::now() - start
    )
        .count();
}

std::int64_t p99(std::vector<std::int64_t> values)
{
    std::sort(values.begin(), values.end());
    return values[(values.size() * 99 + 99) / 100 - 1];
}

void scan(
    const std::vector<AoiEntity>& all,
    AoiEntity observer,
    std::vector<AoiEntity>& matches
)
{
    matches.clear();
    for (const auto& other : all)
    {
        const auto dx = observer.position.x - other.position.x;
        const auto dy = observer.position.y - other.position.y;
        if (dx * dx + dy * dy <=
                static_cast<std::int32_t>(radius * radius) &&
            observer.identity != other.identity)
            matches.push_back(other);
    }
}
} // namespace

int main()
{
    constexpr std::size_t ticks = 100;
    AoiIndex index(48, entities);
    AoiOutbox outbox(budget, budget * AoiOutbox::accountedBytes, 128);
    std::vector<AoiEntity> world;
    std::vector<std::vector<AoiEntity>> previous(entities),
        next(entities);
    for (std::size_t i = 0; i < entities; ++i)
    {
        const auto x = static_cast<std::int32_t>(i % 100);
        const auto y = static_cast<std::int32_t>(i / 100);
        const AoiPoint p{
            x * 40 - 2000 + y % 7,
            y * 40 - 2000 - x % 9};
        const auto id = index.insert(i + 1, p);
        if (!id)
            return EXIT_FAILURE;
        world.push_back({*id, p});
    }
    // Start from one coherent initial view, after every entity
    // exists.
    for (std::size_t i = 0; i < world.size(); ++i)
        index.query(
            world[i].position,
            radius,
            previous[i],
            world[i].identity.id
        );

    std::vector<std::int64_t> gridTimes, scanTimes;
    std::size_t peakFanout = 0, refused = 0;
    for (std::size_t tick = 0; tick < ticks; ++tick)
    {
        const auto started = Clock::now();
        for (std::size_t i = tick % 10; i < world.size(); i += 10)
        {
            auto& entity = world[i];
            const auto step = ((tick / 10) % 2 == 0) ? 17 : -17;
            entity.position.x += step;
            entity.position.y -= step;
            if (!index.move(entity.identity, entity.position))
                return EXIT_FAILURE;
        }
        for (std::size_t i = 0; i < world.size(); ++i)
        {
            const auto& observer = world[i];
            index.query(
                observer.position,
                radius,
                next[i],
                observer.identity.id
            );
            const auto changes = aoiChanges(previous[i], next[i]);
            if (!outbox.append(observer.identity, changes))
                ++refused;
            else
                previous[i].assign(next[i].begin(), next[i].end());
        }
        const auto admitted = outbox.drain(index);
        peakFanout = std::max(peakFanout, admitted.size());
        gridTimes.push_back(nanos(started));

        std::vector<AoiEntity> expected;
        const auto scanning = Clock::now();
        for (std::size_t i = 0; i < world.size(); ++i)
        {
            scan(world, world[i], expected);
            if (next[i] != expected)
            {
                std::cerr << "grid divergence at tick " << tick
                          << " observer " << world[i].identity.id
                          << "\n";
                return EXIT_FAILURE;
            }
        }
        scanTimes.push_back(nanos(scanning));
    }

    rusage usage{};
    if (getrusage(RUSAGE_SELF, &usage) != 0 || refused != 0)
        return EXIT_FAILURE;
    const auto grid = p99(gridTimes);
    std::cout << "{\"entities\":" << entities
              << ",\"ticks\":" << ticks
              << ",\"moves_per_tick\":" << entities / 10
              << ",\"oracle_observer_checks\":" << entities * ticks
              << ",\"grid_tick_p99_ns\":" << grid
              << ",\"oracle_scan_p99_ns\":" << p99(scanTimes)
              << ",\"peak_rss_bytes\":" << usage.ru_maxrss * 1024
              << ",\"peak_fanout\":" << peakFanout
              << ",\"budget\":" << budget
              << ",\"refused\":" << refused << "}\n";
}
