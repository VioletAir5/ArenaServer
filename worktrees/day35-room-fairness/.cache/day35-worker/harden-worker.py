from pathlib import Path
p=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/services/room/worker/src/RoomWorker.cpp');s=p.read_text()
s=s.replace('''            --activeJobs;
            if (job->operations)''','''            --activeJobs;
            if (job->operations) --dataJobs;
            if (job->operations)''',1)
s=s.replace('''                if (activeJobs>=config.maxInflight || (job->operations &&''','''                const auto controlLimit=std::max<std::size_t>(1,config.maxInflight/2);
                const auto dataLimit=std::max<std::size_t>(1,config.maxInflight-1);
                if (activeJobs>=config.maxInflight ||
                    (!job->operations && activeJobs-dataJobs>=controlLimit) ||
                    (job->operations && dataJobs>=dataLimit) || (job->operations &&''',1)
s=s.replace('''                        auto& credit=credits[job->room];++credit.jobs;''','''                        auto& credit=credits[job->room];++credit.jobs;++dataJobs;''',1)
s=s.replace('''    std::size_t activeJobs{0};''','''    std::size_t activeJobs{0},dataJobs{0};''',1)
# Clear a failed empty mailbox insertion without retaining attacker-created keys.
s=s.replace('''                    catch (...)
                    {
                        self->finish(
                            job,''','''                    catch (...)
                    {
                        if (job->operations)
                        {
                            const auto found=self->mailboxes.find(job->room);
                            if (found!=self->mailboxes.end()&&found->second.empty()) self->mailboxes.erase(found);
                        }
                        self->finish(
                            job,''',1)
# An allocation failure in a poll must fence admission rather than terminate.
s=s.replace('''    void pollComputations() noexcept
    {
        for''','''    void pollComputations() noexcept
    try
    {
        for''',1)
s=s.replace('''        pump();
    }
    void armComputePoll() noexcept''','''        pump();
    }
    catch (...)
    {
        stopping.store(true);
        server->stop();
        armComputePoll();
    }
    void armComputePoll() noexcept''',1)
p.write_text(s)