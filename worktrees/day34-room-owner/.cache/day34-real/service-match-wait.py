from pathlib import Path
import re
p=Path('services/lobby/src/LobbyService.cpp');s=p.read_text()
s=s.replace('''            Join,
            Command
''','''            Join,
            Match,
            Command
''')
for name in ['replay','result']:
 pattern=r'capture\(\s*std::unexpected\(\s*'+name+r'->active\s*\? wire::ERR_UNAVAILABLE\s*: wire::ERR_BUSINESS_FAILURE\s*\)\s*\);'
 replacement='''if ('''+name+'''->active)
                        {
                            admitted->kind=Job::RoomWait::Match;
                            capture(internalReply());
                        }
                        else capture(std::unexpected(wire::ERR_BUSINESS_FAILURE));'''
 s,count=re.subn(pattern,replacement,s)
 assert count==(1 if name=='replay' else 2),(name,count)
anchor='''    if (job->roomWait == Job::RoomWait::Join)
'''
new=r'''    if (job->roomWait==Job::RoomWait::Match)
    {
        const auto& request=job->execute;
        const auto& message=request.message();
        const auto found=std::find_if(snapshot->core.queue.entries.begin(),snapshot->core.queue.entries.end(),
            [&](const auto& ticket)
            {
                if (ticket.playerId.value()!=request.player_id()) return false;
                return message.has_match_join_request()
                    ? ticket.joinKey==message.match_join_request().join_key()
                    : ticket.ticketId.value()==message.match_status_request().ticket_id();
            });
        if (found!=snapshot->core.queue.entries.end() &&
            found->lifecycle.state==service::match::TicketState::Assigned && found->active && !found->roomId)
            return;
        job->roomWait=Job::RoomWait::None;
        mutate(job);
        return;
    }
'''
assert anchor in s;s=s.replace(anchor,new+anchor)
p.write_text(s)
print('pending match queries wait within their original bounded job budget')