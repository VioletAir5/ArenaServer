from pathlib import Path
p=Path('/home/wzt/ArenaServer/.cache/worktrees/day34-room-owner/services/lobby/src/LobbyAuthority.cpp');s=p.read_text()
s=s.replace('''                !key.starts_with("replay/"))''','''                !key.starts_with("replay/") && !key.starts_with("room-directory/"))''',1)
s=s.replace('auto archives = assembleReplayArchives(', 'auto archives = inspectReplayArchives(',1)
start=s.index('        for (const auto& archive : *archives)',s.index('    void validateReplays('))
end=s.index('    void bootstrap()',start)
s=s[:start]+'''        for (const auto& archive : *archives)
        {
            if (archive.incarnation > current.meta.incarnation_high_water())
                throw std::invalid_argument("committed replay exceeds incarnation watermark");
            const Identity identity{archive.roomId, archive.incarnation};
            histories.insert(identity);
            const auto actor = actors.find(identity);
            if (actor != actors.end() &&
                (actor->second->tick != archive.lastTick || actor->second->checksum != archive.checksum))
                throw std::invalid_argument("legacy replay tail differs from committed actor metadata");
        }
        for (const auto& [identity, actor] : actors)
            if (actor->tick && !histories.contains(identity))
                throw std::invalid_argument("committed legacy actor has no input history");
        for (const auto id : current.directory->ids())
        {
            const auto* route = current.directory->find(id);
            if (route && route->image.tick && !histories.contains({id.room, id.incarnation}))
                throw std::invalid_argument("committed worker image has no physical replay history");
        }
    }
'''+s[end:]
p.write_text(s)
print('Online replay recovery now calls only structural inspect path')