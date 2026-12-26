from pathlib import Path
import re
root=Path(__file__).resolve().parents[2];src=(root/'services/lobby/src/ReplayArchive.cpp').read_text()
helpers=src[src.index('using Code = ReplayArchiveErrorCode;'):src.index('// The structural instantiation')]
helpers=helpers.replace('    service::room::Snapshot snapshot;','    service::room::Snapshot snapshot;\n    std::uint64_t initialTick{0};')
# Shared private helpers are inline because both old and asynchronous entrypoints use them.
for name in ['fail','integer','parse','sameConfig','charge','known','policy']:
 if name=='fail':helpers=helpers.replace('[[noreturn]] void\nfail(', '[[noreturn]] inline void\nfail(')
 elif name=='integer':helpers=helpers.replace('std::uint64_t integer(', 'inline std::uint64_t integer(')
 elif name=='parse':helpers=helpers.replace('Key parse(', 'inline Key parse(')
 else:helpers=helpers.replace('bool '+name+'(', 'inline bool '+name+'(').replace('void '+name+'(', 'inline void '+name+'(')
extra='''constexpr std::string_view archivePrefix = "room-directory/archive/";
inline std::string archiveKey(RoomIdentity id)
{
    return std::string(archivePrefix) + std::to_string(id.room) + "/" + std::to_string(id.incarnation);
}
inline RoomArchiveHead decodeHead(std::string_view name, std::string_view bytes)
{
    arena::lobby_state::DirectoryArchiveHead in;
    if (bytes.size() > 512 || !parseDirectory(bytes, in) || in.version() != 1 ||
        !in.room_id() || !in.incarnation() || in.pack_digest().size() != 64 || in.pack_group() >= 64 ||
        !std::all_of(in.pack_digest().begin(), in.pack_digest().end(), [](char c) { return (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'); }) ||
        in.archived_through() <= in.initial_tick() || in.record_count() != in.archived_through() - in.initial_tick() ||
        in.source_bytes() < in.record_count() ||
        (in.record_count() <= UINT64_MAX / (authorityCodecMaxBytes + 256) && in.source_bytes() > in.record_count() * (authorityCodecMaxBytes + 256)))
        fail(Code::Invalid, "invalid canonical archive head");
    RoomArchiveHead out{{in.room_id(), in.incarnation()}, {in.pack_digest(), in.pack_group()},
                        in.initial_tick(), in.archived_through(), in.record_count(), in.source_bytes()};
    if (name != archiveKey(out.identity)) fail(Code::Invalid, "noncanonical archive head key");
    return out;
}
struct Input
{
    /// Borrowed original values; the caller retains their immutable snapshot.
    std::vector<Key> keys;
    /// Current complete actor anchors, not archive-file history.
    std::map<Identity, Anchor> anchors;
};
'''
scan=src[src.index('    if (!maxRecords ||'):src.index('    ReadResult out;')]
scan=scan.replace('    std::size_t directoryExtents = 0;','    std::size_t directoryExtents = 0;\n    std::map<Identity, RoomArchiveHead> heads;')
scan=scan.replace('Anchor{decoded->policy.actor, decoded->actor}', 'Anchor{decoded->policy.actor, decoded->actor, record.initial_tick()}')
needle='''        else if (name.starts_with("room-directory/"))
            fail(Code::Invalid, "unknown directory archive record");'''
assert needle in scan
scan=scan.replace(needle,'''        else if (name.starts_with(archivePrefix) && allowHeads)
        {
            auto head = decodeHead(name, bytes);
            const Identity id{head.identity.room, head.identity.incarnation};
            claim(id.first, id.second, nullptr);
            if (!heads.emplace(id, std::move(head)).second) fail(Code::Invalid, "duplicate canonical archive head");
            directoryPresent = true;
        }
'''+needle)
scan+='''    for (const auto& [id, head] : heads)
    {
        const auto anchor = anchors.find(id);
        if (anchor == anchors.end() || head.initialTick != anchor->second.initialTick || head.archivedThrough >= anchor->second.snapshot.tick)
            fail(Code::Invalid, "archive head disagrees with current directory anchor");
    }
    return {std::move(keys), std::move(anchors)};
'''
scan='inline Input scan(const AtomicJournal::Snapshot& snapshot, std::size_t maxRecords, bool allowHeads)\n{\n'+scan+'}\n'
body=src[src.index('        std::optional<service::room::ReplayLog> segment;'):src.index('    for (const auto& [id, anchor] : anchors)')]
assert body.endswith('    }\n')
body=body[:-6]
body=body.replace('policy(segment->config, segment->checkpoint, limits, key);','policy(segment->config, segment->checkpoint, limits.perFile, key);')
body=body.replace('limits.maxFileBytes','limits.maxTotalBytes').replace('limits.maxTicks','limits.maxTotalTicks').replace('limits.maxMembers','limits.perFile.maxMembers').replace('limits.maxInputsPerTick','limits.perFile.maxInputsPerTick')
body=body.replace('            directoryHistory = false;','            directoryHistory.push_back(false);')
body=body.replace('if (directoryHistory && !key.directory)','if (directoryHistory[index] && !key.directory)').replace('directoryHistory = directoryHistory || key.directory;','directoryHistory[index] = directoryHistory[index] || key.directory;')
needle='            charge(totalBytes, header, limits.maxTotalBytes, key);'
body=body.replace(needle,needle+'\n            if (header > limits.perFile.maxFileBytes) fail(Code::Capacity, "replay per-file byte limit exceeded", &key);')
needle='''        auto tickIndex = segment->checkpoint.tick;'''
body=body.replace(needle,'''        if (tail.lastTick > limits.perFile.maxTicks || segment->ticks.size() > limits.perFile.maxTicks - tail.lastTick)
            fail(Code::Capacity, "replay per-file tick limit exceeded", &key);
'''+needle)
needle='''            if (count > UINT64_MAX - archive.fileBytes)'''
body=body.replace(needle,'''            if (archive.fileBytes > limits.perFile.maxFileBytes || count > limits.perFile.maxFileBytes - archive.fileBytes)
                fail(Code::Capacity, "replay per-file byte limit exceeded", &key);
'''+needle)
body=re.sub(r'            archive\.log\.ticks\.reserve\(\s*archive\.log\.ticks\.size\(\) \+ segment->ticks\.size\(\)\s*\);\n','',body)
finish=src[src.index('    for (const auto& [id, anchor] : anchors)'):src.index('ReplayArchiveError allocationFailure()')]
assert finish.endswith('}\n')
finish=finish[:-2].replace('policy(anchor.config, anchor.snapshot, limits, key);','policy(anchor.config, anchor.snapshot, limits.perFile, key);').replace('limits.maxFileBytes','limits.maxTotalBytes')
finish=finish.replace('            charge(totalBytes, bytes, limits.maxTotalBytes, key);','            charge(totalBytes, bytes, limits.maxTotalBytes, key);\n            if (bytes > limits.perFile.maxFileBytes) fail(Code::Capacity, "replay per-file byte limit exceeded", &key);')
finish=finish.replace('    return out;','    return std::move(out);')
acc='''/** @brief Shares the exact payload/checkpoint consumer across both storage paths.
 * Each identity owns its legacy-to-directory state even when packs interleave.
 */
template <bool Physics> class Accumulator
{
public:
    Accumulator(std::map<Identity, Anchor> values, ReplayArchiveReadLimits policy)
        : anchors(std::move(values)), limits(policy)
    {
        out.archives.reserve(anchors.size());
        out.tails.reserve(anchors.size());
    }
    void consume(const Key& key)
    {
'''+body+'''    }
    ReadResult finish()
    {
'''+finish+'''    }
private:
    /// Final current-state anchors and caller's explicit aggregate/file budgets.
    std::map<Identity, Anchor> anchors;
    ReplayArchiveReadLimits limits;
    /// One history/config/checkpoint and phase flag per actor identity.
    ReadResult out;
    std::map<Identity, std::size_t> groups;
    std::vector<bool> directoryHistory;
    /// Encoded output charges; decoded collections remain bounded by these and codec limits.
    std::uint64_t totalBytes{0}, totalTicks{0};
};
inline ReplayArchiveError allocationFailure()
{
    return {Code::Capacity, "replay assembly allocation failed", {}, {}, {}};
}
'''
header='''/** @file
 * @brief Private shared typed consumer; it is not a public provider interface.
 */
#pragma once
#include <algorithm>
#include <charconv>
#include <map>
#include <new>
#include <string_view>
#include <tuple>
#include <utility>
#include "lobby/ReplayArchive.h"
#include "lobby/RoomDirectory.h"
#include "lobby/AuthorityCodec.h"
#include "lobby_state.pb.h"
#include "room/RoomWire.h"
namespace service::lobby::replay_detail
{
'''+helpers+extra+scan+acc+'}\n'
(root/'.cache/archive-view/ReplayArchiveDetail.candidate.h').write_text(header)
new='''/** @file
 * @brief Retains the strict snapshot-only replay entrypoints.
 */
#include "lobby/ReplayArchive.h"
#include "ReplayArchiveDetail.h"
namespace service::lobby
{
namespace
{
using namespace replay_detail;
template<bool Physics> ReadResult readArchives(const AtomicJournal::Snapshot& snapshot, service::room::ReplayFileLimits limits, std::size_t maxRecords)
{
    auto input = scan(snapshot, maxRecords, false);
    ReplayArchiveReadLimits budget{limits, limits.maxTicks, limits.maxFileBytes, maxRecords};
    Accumulator<Physics> consumer(std::move(input.anchors), budget);
    for (const auto& key : input.keys) consumer.consume(key);
    return consumer.finish();
}
}
'''+src[src.index('std::expected<std::vector<ReplayArchiveTail>, ReplayArchiveError>'):]
(root/'.cache/archive-view/ReplayArchive.candidate.cpp').write_text(new)
print('Prepared shared typed consumer and strict old wrappers in cache only')