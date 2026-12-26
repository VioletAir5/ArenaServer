from pathlib import Path
import shutil
root=Path.cwd(); out=root/'.cache/day34-authority/logging-20261103-220814-process'; shutil.copytree(root/'build/tests/room/full-journey-report',out,dirs_exist_ok=True)
p=root/'services/lobby/src/LobbyAuthority.cpp'; s=p.read_text()
s=s.replace('    bool phase{false}, result{false};','    bool tick{false}, phase{false}, result{false};',1)
s=s.replace('''        if (!image->managed)
            continue;
        const auto old = before.roomImages.find(id);''','''        const auto old = before.roomImages.find(id);
        const bool tick = old != before.roomImages.end() &&
                          old->second->actor.tick < image->actor.tick;
        if (!image->managed)
        {
            if (tick)
                events.push_back({image, true, false, false});
            continue;
        }''',1)
s=s.replace('''        if (phase || result)
            events.push_back({image, phase, result});''','''        if (tick || phase || result)
            events.push_back({image, tick, phase, result});''',1)
s=s.replace('''        const auto& image = *event.image;
        const auto& managed = *image.managed;''','''        const auto& image = *event.image;
        if (event.tick)
            try
            {
                spdlog::info(
                    "event=room_tick room_id={} incarnation={} tick={} checksum={}",
                    image.actor.roomId.value(), image.actor.incarnation,
                    image.actor.tick, image.actor.checksum);
            }
            catch (...) {}
        if (!image.managed)
            continue;
        const auto& managed = *image.managed;''',1)
p.write_text(s)