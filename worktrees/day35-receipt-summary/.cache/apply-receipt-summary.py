from pathlib import Path
import json,hashlib,subprocess
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-receipt-summary');cache=root/'.cache/receipt-summary';cache.mkdir(parents=True,exist_ok=True)
paths=['services/lobby/include/lobby/RoomDirectory.h','services/lobby/src/RoomDirectory.cpp','services/lobby/src/RoomCoordinator.cpp','tests/lobby/RoomMigrationTest.cpp','tests/lobby/RoomCoordinatorTest.cpp']
assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip()=='47eda331df669528728ebc2ec26149d21f54ca9a'
assert not subprocess.check_output(['git','status','--porcelain'],cwd=root,text=True).strip()
manifest={'base':'47eda331df669528728ebc2ec26149d21f54ca9a','before':{}}
for name in paths:
 b=(root/name).read_bytes();manifest['before'][name]=hashlib.sha256(b).hexdigest();p=cache/'before'/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(b)
(cache/'source-manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
def change(name,old,new):
 p=root/name;s=p.read_text();assert s.count(old)==1,(name,s.count(old),old[:80]);p.write_text(s.replace(old,new))
change(paths[0],'    const RoomRouteRecord* find(RoomIdentity) const noexcept;', '''    const RoomRouteRecord* find(RoomIdentity) const noexcept;
    /** @brief Observes immutable record ownership without retaining payload.
     * Unchanged records share this control-block identity across directories.
     * A changed or recovered record has a new identity. The weak handle owns
     * neither a directory nor its durable journal snapshot.
     */
    std::weak_ptr<const RoomRouteRecord>
    weakRecord(RoomIdentity) const noexcept;''')
change(paths[1],'const RoomArchiveHead*\nRoomDirectory::archive(','''std::weak_ptr<const RoomRouteRecord>
RoomDirectory::weakRecord(RoomIdentity id) const noexcept
{
    const auto found = m_rooms.find(id);
    if (found == m_rooms.end())
        return {};
    return found->second;
}
const RoomArchiveHead*
RoomDirectory::archive(''')
change(paths[2],'    /** @brief Bounds derived candidates by snapshot, qualification\n     * and time. */', '''    /** @brief Summarizes only applied receipts over one time interval. */
    struct ReceiptMemo
    {
        /// Sorted lifetime identity for linear reuse by the next work view.
        RoomIdentity room;
        /// Control-block identity prevents ABA without retaining old payloads.
        std::weak_ptr<const RoomRouteRecord> record;
        /// Clock rollback before this point requires a fresh scan.
        std::int64_t evaluatedAt{0};
        /// Existing expired receipts still require Control pruning.
        bool expired{false};
        /// Strictly future applied expiry; INT64_MAX remains a valid value.
        std::optional<std::int64_t> nextFuture;
    };
    /** @brief Bounds derived candidates by snapshot, qualification
     * and time. */''')
change(paths[2],'        std::vector<WorkItem> items;','''        std::vector<WorkItem> items;
        /// Sorted weak summaries contain no prior directory or snapshot owner.
        std::vector<ReceiptMemo> receipts;''')
change(paths[2],'        auto next = std::make_shared<WorkView>();\n        next->revision', '''        const auto previous = workView;
        auto next = std::make_shared<WorkView>();
        next->revision''')
change(paths[2],'        next->items.reserve(snapshot->roomImages.size());\n        const auto nowNanos', '''        next->items.reserve(snapshot->roomImages.size());
        next->receipts.reserve(snapshot->roomImages.size());
        std::size_t previousReceipt = 0;
        const auto nowNanos''')
change(paths[2],'            const auto* route = snapshot->directory->find(id);\n            if (!route ||\n                route->lifecycle == RoomRouteLifecycle::Retired ||\n                manualPending(*snapshot, id))', '''            const auto record = snapshot->directory->weakRecord(id);
            const auto route = record.lock();
            if (!route ||
                route->lifecycle == RoomRouteLifecycle::Retired ||
                manualPending(*snapshot, id))''')
change(paths[2],'''            bool expired = false;
            for (const auto& [key, receipt] : route->receipts)
            {
                (void)key;
                if (!receipt.applied)
                    continue;
                if (receipt.expiresAt <= nowNanos)
                    expired = true;
                else if (!next->nextReceipt || receipt.expiresAt < *next->nextReceipt)
                    next->nextReceipt = receipt.expiresAt;
            }
            if (expired)''', '''            ReceiptMemo memo{id, record, nowNanos, false, {}};
            const ReceiptMemo* cached = nullptr;
            if (previous)
            {
                while (previousReceipt < previous->receipts.size() &&
                       previous->receipts[previousReceipt].room < id)
                    ++previousReceipt;
                if (previousReceipt < previous->receipts.size() &&
                    previous->receipts[previousReceipt].room == id)
                    cached = &previous->receipts[previousReceipt];
            }
            const bool reusable = cached &&
                !cached->record.owner_before(record) &&
                !record.owner_before(cached->record) &&
                nowNanos >= cached->evaluatedAt &&
                (!cached->nextFuture || nowNanos < *cached->nextFuture);
            if (reusable)
                memo = *cached;
            else
                for (const auto& [key, receipt] : route->receipts)
                {
                    (void)key;
                    if (!receipt.applied)
                        continue;
                    if (receipt.expiresAt <= nowNanos)
                        memo.expired = true;
                    else if (!memo.nextFuture || receipt.expiresAt < *memo.nextFuture)
                        memo.nextFuture = receipt.expiresAt;
                }
            if (memo.nextFuture &&
                (!next->nextReceipt || *memo.nextFuture < *next->nextReceipt))
                next->nextReceipt = memo.nextFuture;
            const bool expired = memo.expired;
            next->receipts.push_back(std::move(memo));
            if (expired)''')
print('THREE_SOURCE_FILES_APPLIED_ISOLATED_NO_BUILD')