from pathlib import Path
p=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/services/lobby/src/RoomCoordinator.cpp');s=p.read_text()
old='''        std::string owner, fingerprint;
        std::uint64_t epoch{0};''';new='''        /// Confirmed process instance; a restart cannot reuse its grant.
        std::string owner;
        /// Canonical ownership epoch, independent of advancing tick images.
        std::uint64_t epoch{0};''';assert s.count(old)==1;s=s.replace(old,new)
old='''    } /** @brief Reinstalls a WAL-authorized cache before any isolated
         calculation. */''';new='''    } /** @brief Confirms one cache grant per worker instance and ownership epoch. */''';assert s.count(old)==1;s=s.replace(old,new)
s=s.replace('''        const auto proof = roomImageFingerprint(id, route.image);
        auto found = installed.find(id);''','''        auto found = installed.find(id);''',1)
s=s.replace('''            found->second.epoch == route.ownerEpoch &&
            found->second.fingerprint == proof)''','''            found->second.epoch == route.ownerEpoch)''',1)
s=s.replace('''            execute(std::move(route));
            return;
        }
        pb::ActivateRequest request;''','''            // Execute carries the current canonical base; advancing an image
            // does not grant ownership again. UUID/epoch changes still activate.
            execute(std::move(route));
            return;
        }
        pb::ActivateRequest request;''',1)
s=s.replace('''            [self = shared_from_this(),
             route = std::move(route),
             proof](auto result) mutable''','''            [self = shared_from_this(),
             route = std::move(route)](auto result) mutable''',1)
s=s.replace('''                    route.owner,
                    proof,
                    route.ownerEpoch''','''                    route.owner,
                    route.ownerEpoch''',1)
p.write_text(s)