from pathlib import Path
p=Path('services/lobby/src/LobbyService.cpp');s=p.read_text()
start=s.index('''            if (message.has_room_snapshot_request())
                command.kind = CommandKind::Snapshot;''')
end=s.index('''            {\n                const auto& value = message.room_ready_request();''',start)
s=s[:start]+'''            if (message.has_room_ready_request())\n'''+s[end:]
old='''    if (!queryImageCurrent(*image->second, context))
    {
        job->roomWait = Job::RoomWait::Query;
        coordinator.wake();
        return;
    }
    service::room::RuntimeCommandResult result;
    const auto permitted = service::room::authorizeRoomQuery(*image->second, command, context);
    if (!permitted)
        result.error = permitted.error();
    finish(encodeRoomReply(command, result, *image->second));'''
new='''    service::room::RuntimeCommandResult result;
    const auto permitted = service::room::authorizeRoomQuery(*image->second, command, context);
    if (!permitted)
        result.error = permitted.error();
    else if (!queryImageCurrent(*image->second, context))
    {
        job->roomWait = Job::RoomWait::Query;
        coordinator.wake();
        return;
    }
    finish(encodeRoomReply(command, result, *image->second));'''
assert old in s;s=s.replace(old,new,1);p.write_text(s)