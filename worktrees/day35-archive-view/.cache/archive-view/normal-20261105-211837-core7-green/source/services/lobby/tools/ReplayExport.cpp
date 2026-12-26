/** @file
 * @brief Exports complete synced Lobby replay histories while holding
 * its offline journal lock.
 */
#include <unistd.h>

#include <charconv>
#include <chrono>
#include <filesystem>
#include <iostream>
#include <memory>
#include <optional>
#include <set>
#include <string>
#include <string_view>
#include <thread>
#include <vector>

#include <boost/asio/io_context.hpp>

#include "lobby/ReplayArchiveView.h"

namespace
{
using namespace std::chrono_literals;
using Store = service::lobby::AtomicJournal;
struct Runtime
{
    boost::asio::io_context context;
    std::unique_ptr<Store> store;
    std::unique_ptr<service::lobby::ReplayArchiveStore> archive;
    std::unique_ptr<service::lobby::ReplayArchiveViewReader> reader;
    /** @brief Pumps one shutdown polling budget. False only reports a
     * timeout; destruction of the owned Store still joins its real
     * writer and can wait beyond this budget. No thread is detached
     * or forcefully terminated.
     */
    bool close() noexcept
    {
        if (reader)
            reader->stop();
        if (archive)
            archive->stop();
        if (store)
            store->stop();
        const auto closed = [&]
        {
            return (!reader || reader->stats().closed) &&
                   (!archive || archive->stats().closed) &&
                   (!store || store->stats().closed);
        };
        const auto end = std::chrono::steady_clock::now() + 5s;
        while (!closed() && std::chrono::steady_clock::now() < end)
        {
            try
            {
                context.restart();
                context.run_for(5ms);
            }
            catch (...)
            {
                return false;
            }
            std::this_thread::sleep_for(1ms);
        }
        return closed();
    }
    ~Runtime()
    {
        close();
    }
};
void quoted(std::ostream& out, std::string_view value)
{
    constexpr char hex[] = "0123456789abcdef";
    out << '"';
    for (const unsigned char c : value)
        if (c == '"' || c == '\\')
            out << '\\' << static_cast<char>(c);
        else if (c < 32)
            out << "\\u00" << hex[c >> 4] << hex[c & 15];
        else
            out << static_cast<char>(c);
    out << '"';
}
int error(
    Runtime& runtime,
    std::string_view status,
    std::string_view reason,
    const service::lobby::ReplayArchiveError* detail = nullptr
)
{
    const bool closed = runtime.close();
    std::cout << "{\"status\":";
    quoted(std::cout, closed ? status : "cleanup");
    std::cout << ",\"reason\":";
    quoted(
        std::cout,
        closed ? reason
               : "offline reader exceeded shutdown polling budget"
    );
    if (detail)
    {
        if (detail->roomId)
            std::cout << ",\"room_id\":\"" << *detail->roomId << '\"';
        if (detail->incarnation)
            std::cout << ",\"incarnation\":\"" << *detail->incarnation
                      << '\"';
        if (detail->tick)
            std::cout << ",\"tick\":\"" << *detail->tick << '\"';
    }
    std::cout << "}\n";
    return 2;
}
std::string filename(const service::lobby::ReplayArchive& archive)
{
    return "room-" +
           std::to_string(archive.log.checkpoint.roomId.value()) +
           "-incarnation-" +
           std::to_string(archive.log.checkpoint.incarnation) +
           ".arena";
}
bool unoccupied(const std::filesystem::path& path)
{
    std::error_code failure;
    const auto status = std::filesystem::symlink_status(
        path,
        failure
    );
    return (!failure ||
            failure == std::errc::no_such_file_or_directory) &&
           status.type() == std::filesystem::file_type::not_found;
}
struct Options
{
    /// No Store or directory is created solely to parse options.
    std::filesystem::path state, output, archive;
    Store::Config journal;
    service::lobby::ReplayArchiveStore::Config disk;
    service::lobby::ReplayArchiveViewReader::Limits view;
    service::lobby::ReplayArchiveReadLimits replay;
};
template <class T>
bool number(std::string_view value, T& output, std::uint64_t maximum)
{
    std::uint64_t parsed = 0;
    const auto result = std::from_chars(
        value.data(),
        value.data() + value.size(),
        parsed
    );
    if (result.ec != std::errc{} ||
        result.ptr != value.data() + value.size() || !parsed ||
        parsed > maximum)
        return false;
    output = static_cast<T>(parsed);
    return true;
}
bool arguments(int argc, char** argv, Options& o)
{
    std::set<std::string_view> seen;
    for (int i = 1; i < argc; i += 2)
    {
        if (i + 1 == argc)
            return false;
        const std::string_view key(argv[i]), value(argv[i + 1]);
        if (!seen.insert(key).second || value.empty())
            return false;
        if (key == "--state-dir")
            o.state = value;
        else if (key == "--output-dir")
            o.output = value;
        else if (key == "--archive-dir")
            o.archive = value;
        else if (key == "--max-state-bytes")
        {
            if (!number(
                    value,
                    o.journal.maxStateBytes,
                    256ULL * 1024 * 1024
                ))
                return false;
        }
        else if (key == "--max-journal-bytes")
        {
            if (!number(
                    value,
                    o.journal.maxBytes,
                    1024ULL * 1024 * 1024
                ))
                return false;
        }
        else if (key == "--max-keys")
        {
            if (!number(value, o.journal.maxKeys, 1000000))
                return false;
        }
        else if (key == "--max-total-ticks")
        {
            if (!number(value, o.replay.maxTotalTicks, 2000000))
                return false;
        }
        else if (key == "--max-total-bytes")
        {
            if (!number(
                    value,
                    o.replay.maxTotalBytes,
                    1024ULL * 1024 * 1024
                ))
                return false;
        }
        else if (key == "--max-file-ticks")
        {
            if (!number(value, o.replay.perFile.maxTicks, 2000000))
                return false;
        }
        else if (key == "--max-file-bytes")
        {
            if (!number(
                    value,
                    o.replay.perFile.maxFileBytes,
                    1024ULL * 1024 * 1024
                ))
                return false;
        }
        else if (key == "--archive-max-bytes")
        {
            if (!number(
                    value,
                    o.disk.maxBytes,
                    16ULL * 1024 * 1024 * 1024
                ))
                return false;
        }
        else if (key == "--archive-max-files")
        {
            if (!number(value, o.disk.maxFiles, 65536))
                return false;
        }
        else if (key == "--view-max-heads")
        {
            if (!number(value, o.view.maxHeads, 65536))
                return false;
        }
        else if (key == "--view-max-packs")
        {
            if (!number(value, o.view.maxPacks, 65536))
                return false;
        }
        else if (key == "--view-max-groups")
        {
            if (!number(value, o.view.maxGroups, 4194304))
                return false;
        }
        else if (key == "--view-max-records")
        {
            if (!number(value, o.view.maxSourceRecords, 2000000))
                return false;
        }
        else if (key == "--view-max-source-bytes")
        {
            if (!number(
                    value,
                    o.view.maxSourceBytes,
                    16ULL * 1024 * 1024 * 1024
                ))
                return false;
        }
        else if (key == "--view-max-metadata-bytes")
        {
            if (!number(
                    value,
                    o.view.maxMetadataBytes,
                    256ULL * 1024 * 1024
                ))
                return false;
        }
        else
            return false;
    }
    o.replay.maxSnapshotKeys = o.journal.maxKeys;
    return !o.state.empty() && !o.output.empty();
}
/** @brief Waits for a finite offline operation while its real
 * physical Store loan and callback remain owned by Runtime. */
template <class T, class Start>
std::optional<T> wait(Runtime& runtime, Start&& start)
{
    auto result = std::make_shared<std::optional<T>>();
    if (!start([result](T value)
               { result->emplace(std::move(value)); }))
        return std::nullopt;
    const auto end = std::chrono::steady_clock::now() + 60s;
    while (!*result && std::chrono::steady_clock::now() < end)
    {
        runtime.context.restart();
        runtime.context.run_for(5ms);
        std::this_thread::yield();
    }
    if (!*result)
        return std::nullopt;
    return std::move(**result);
}
int run(int argc, char** argv)
{
    Runtime runtime;
    Options options;
    if (!arguments(argc, argv, options))
        return error(
            runtime,
            "invalid",
            "invalid or repeated replay export option; --state-dir "
            "and --output-dir are required"
        );
    const auto& state = options.state;
    const auto& output = options.output;
    std::error_code failure;
    const auto stateStatus = std::filesystem::symlink_status(
        state,
        failure
    );
    if (failure || !std::filesystem::is_directory(stateStatus))
        return error(
            runtime,
            "invalid",
            "state directory must be an existing nonsymlink directory"
        );
    const auto journalStatus = std::filesystem::symlink_status(
        state / "authority.wal",
        failure
    );
    if (failure || !std::filesystem::is_regular_file(journalStatus) ||
        std::filesystem::file_size(
            state / "authority.wal",
            failure
        ) == 0 ||
        failure)
        return error(
            runtime,
            "invalid",
            "state directory has no existing regular journal"
        );
    try
    {
        auto config = options.journal;
        config.directory = state;
        runtime.store = std::make_unique<Store>(
            runtime.context.get_executor(),
            config
        );
    }
    catch (...)
    {
        return error(
            runtime,
            "unavailable",
            "cannot acquire and recover the stopped Lobby journal"
        );
    }
    const auto snapshot = runtime.store->snapshot();
    using namespace service::lobby;
    std::expected<std::vector<ReplayArchive>, ReplayArchiveError>
        archives;
    const std::string prefix = "room-directory/archive/";
    const auto headBegin = snapshot->values.lower_bound(prefix);
    const bool heads = headBegin != snapshot->values.end() &&
                       headBegin->first.starts_with(prefix);
    if (heads)
    {
        const auto archiveStatus = std::filesystem::symlink_status(
            options.archive,
            failure
        );
        if (options.archive.empty() || failure ||
            !std::filesystem::is_directory(archiveStatus))
            return error(
                runtime,
                "invalid",
                "canonical archive heads require --archive-dir "
                "naming an existing nonsymlink directory"
            );
        try
        {
            auto config = options.disk;
            config.directory = options.archive;
            runtime.archive = std::make_unique<ReplayArchiveStore>(
                runtime.context.get_executor(),
                config
            );
            runtime
                .reader = std::make_unique<ReplayArchiveViewReader>(
                *runtime.archive,
                options.view
            );
        }
        catch (...)
        {
            return error(
                runtime,
                "unavailable",
                "cannot lock and validate the archive directory"
            );
        }
        auto view = wait<ReplayArchiveViewReader::ViewResult>(
            runtime,
            [&](auto completion)
            {
                return runtime.reader->validate(
                    *snapshot,
                    std::move(completion)
                );
            }
        );
        if (!view)
            return error(
                runtime,
                "unavailable",
                "archive validation was rejected or did not complete"
            );
        if (!*view)
            archives = std::unexpected(std::move(view->error()));
        else
        {
            auto result = wait<
                ReplayArchiveViewReader::AssembleResult>(
                runtime,
                [&](auto completion)
                {
                    return runtime.reader->assemble(
                        snapshot,
                        **view,
                        options.replay,
                        std::move(completion)
                    );
                }
            );
            if (!result)
                return error(
                    runtime,
                    "unavailable",
                    "archive replay was rejected or did not complete"
                );
            archives = std::move(*result);
        }
    }
    else
        archives = assembleReplayArchivesWithLimits(
            *snapshot,
            options.replay
        );
    if (!archives)
    {
        using Code = service::lobby::ReplayArchiveErrorCode;
        return error(
            runtime,
            archives.error().code == Code::Capacity ? "limit"
            : archives.error().code == Code::Desync ? "desync"
            : archives.error().code == Code::Io     ? "io"
            : archives.error().code == Code::Unavailable
                ? "unavailable"
            : archives.error().code == Code::Cancelled ? "cancelled"
                                                       : "invalid",
            archives.error().reason,
            &archives.error()
        );
    }
    std::filesystem::create_directories(output, failure);
    if (failure ||
        !std::filesystem::is_directory(
            std::filesystem::symlink_status(output, failure)
        ) ||
        failure)
        return error(runtime, "io", "cannot use output directory");
    for (const auto& archive : *archives)
        if (!unoccupied(output / filename(archive)) ||
            !unoccupied(output / (filename(archive) + ".part")))
            return error(
                runtime,
                "io",
                "refusing to overwrite an existing archive path"
            );
    for (const auto& archive : *archives)
    {
        const auto final = output / filename(archive);
        const auto partial = output / (filename(archive) + ".part");
        auto result = service::room::writeReplayFile(
            partial,
            archive.log,
            options.replay.perFile
        );
        if (!result)
            return error(
                runtime,
                "io",
                "cannot complete replay archive output"
            );
        // A hard-link publication refuses an existing destination
        // atomically.
        if (::link(partial.c_str(), final.c_str()) != 0)
            return error(
                runtime,
                "io",
                "cannot publish completed replay archive"
            );
        if (::unlink(partial.c_str()) != 0)
            return error(
                runtime,
                "io",
                "cannot retire completed replay temporary path"
            );
    }
    if (!runtime.close())
        return error(
            runtime,
            "cleanup",
            "offline reader exceeded shutdown polling budget"
        );
    std::cout << "{\"status\":\"ok\",\"revision\":\""
              << snapshot->revision << "\",\"max_total_ticks\":\""
              << options.replay.maxTotalTicks
              << "\",\"max_total_bytes\":\""
              << options.replay.maxTotalBytes
              << "\",\"max_file_bytes\":\""
              << options.replay.perFile.maxFileBytes
              << "\",\"files\":[";
    bool first = true;
    for (const auto& archive : *archives)
    {
        if (!first)
            std::cout << ',';
        first = false;
        std::cout << "{\"file\":";
        quoted(std::cout, filename(archive));
        std::cout << ",\"room_id\":\""
                  << archive.log.checkpoint.roomId.value()
                  << "\",\"incarnation\":\""
                  << archive.log.checkpoint.incarnation
                  << "\",\"ticks\":\"" << archive.log.ticks.size()
                  << "\",\"final_tick\":\""
                  << archive.finalSnapshot.tick
                  << "\",\"checksum\":\""
                  << archive.finalSnapshot.checksum << "\"}";
    }
    std::cout << "]}\n";
    return std::cout ? 0 : 2;
}
} // namespace
int main(int argc, char** argv)
{
    try
    {
        return run(argc, argv);
    }
    catch (...)
    {
        std::cout << "{\"status\":\"io\",\"reason\":\"replay export "
                     "failed\"}\n";
        return 2;
    }
}
