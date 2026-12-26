/** @file
 * @brief Retains the strict snapshot-only replay entrypoints.
 */
#include "lobby/ReplayArchive.h"

#include "ReplayArchiveDetail.h"
namespace service::lobby
{
namespace
{
using namespace replay_detail;
template <bool Physics>
ReadResult readArchives(
    const AtomicJournal::Snapshot& snapshot,
    service::room::ReplayFileLimits limits,
    std::size_t maxRecords
)
{
    auto input = scan(snapshot, maxRecords, false);
    ReplayArchiveReadLimits budget{
        limits,
        limits.maxTicks,
        limits.maxFileBytes,
        maxRecords
    };
    Accumulator<Physics> consumer(std::move(input.anchors), budget);
    for (const auto& key : input.keys)
        consumer.consume(key);
    return consumer.finish();
}
} // namespace
std::expected<std::vector<ReplayArchiveTail>, ReplayArchiveError>
inspectReplayArchives(
    const AtomicJournal::Snapshot& snapshot,
    service::room::ReplayFileLimits limits,
    std::size_t maxRecords
)
try
{
    return readArchives<false>(snapshot, limits, maxRecords).tails;
}
catch (const replay_detail::Failure& failure)
{
    return std::unexpected(failure.error);
}
catch (const std::bad_alloc&)
{
    return std::unexpected(replay_detail::allocationFailure());
}

std::expected<std::vector<ReplayArchive>, ReplayArchiveError>
assembleReplayArchives(
    const AtomicJournal::Snapshot& snapshot,
    service::room::ReplayFileLimits limits,
    std::size_t maxRecords
)
try
{
    return readArchives<true>(snapshot, limits, maxRecords).archives;
}
catch (const replay_detail::Failure& failure)
{
    return std::unexpected(failure.error);
}
catch (const std::bad_alloc&)
{
    return std::unexpected(replay_detail::allocationFailure());
}
namespace
{
template <bool Physics>
replay_detail::ReadResult readWithLimits(
    const AtomicJournal::Snapshot& snapshot,
    ReplayArchiveReadLimits limits
)
{
    if (!limits.maxTotalTicks || limits.maxTotalTicks > 2000000 ||
        !limits.maxTotalBytes ||
        limits.maxTotalBytes > 1024ULL * 1024 * 1024 ||
        !limits.perFile.maxFileBytes || !limits.perFile.maxTicks ||
        !limits.perFile.maxMembers ||
        !limits.perFile.maxInputsPerTick ||
        !limits.perFile.maxHistoryTicks)
        replay_detail::fail(
            ReplayArchiveErrorCode::Capacity,
            "invalid aggregate replay limits"
        );
    auto input = replay_detail::scan(
        snapshot,
        limits.maxSnapshotKeys,
        false
    );
    replay_detail::Accumulator<Physics> consumer(
        std::move(input.anchors),
        limits
    );
    for (const auto& key : input.keys)
        consumer.consume(key);
    return consumer.finish();
}
} // namespace
std::expected<std::vector<ReplayArchiveTail>, ReplayArchiveError>
inspectReplayArchivesWithLimits(
    const AtomicJournal::Snapshot& snapshot,
    ReplayArchiveReadLimits limits
)
try
{
    return readWithLimits<false>(snapshot, limits).tails;
}
catch (replay_detail::Failure& failure)
{
    return std::unexpected(std::move(failure.error));
}
catch (const std::bad_alloc&)
{
    return std::unexpected(
        ReplayArchiveError{
            ReplayArchiveErrorCode::Capacity,
            {},
            {},
            {},
            {}
        }
    );
}
std::expected<std::vector<ReplayArchive>, ReplayArchiveError>
assembleReplayArchivesWithLimits(
    const AtomicJournal::Snapshot& snapshot,
    ReplayArchiveReadLimits limits
)
try
{
    return readWithLimits<true>(snapshot, limits).archives;
}
catch (replay_detail::Failure& failure)
{
    return std::unexpected(std::move(failure.error));
}
catch (const std::bad_alloc&)
{
    return std::unexpected(
        ReplayArchiveError{
            ReplayArchiveErrorCode::Capacity,
            {},
            {},
            {},
            {}
        }
    );
}
} // namespace service::lobby
