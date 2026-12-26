from pathlib import Path
p=Path('services/lobby/src/RoomCoordinator.cpp')
s=p.read_text()
s=s.replace('    struct Health\n', '''    enum class Lane { Data, Control };
    struct JobKey
    {
        RoomIdentity room;
        std::string owner;
        std::uint64_t epoch{0};
        Lane lane{Lane::Control};
        auto operator<=>(const JobKey&) const = default;
    };
    using Token = std::uint64_t;
    /** @brief Restores the exact physical loan across nested continuations. */
    struct JobScope
    {
        State& state;
        Token previous;
        JobScope(State& value, Token token):state(value),previous(value.currentJob)
        { state.currentJob=token; }
        ~JobScope() { state.currentJob=previous; }
    };
    struct Health
''')
s=s.replace(', client(executor, config.client)', ', client(executor, config.client)\n        , controlClient(executor, config.client)\n        , hintClient(executor, config.client)')
s=s.replace('counts.rpcInflight = client.inflight();','counts.rpcInflight = client.inflight()+controlClient.inflight()+hintClient.inflight();')
a=s.index('    void done(RoomIdentity id, bool success = false)')
b=s.index('    /** @brief Keeps the physical RPC loan',a)
s=s[:a]+'''    void done(RoomIdentity id, bool success = false)
    {
        const auto found=running.find(currentJob);
        if(found==running.end() || found->second.room!=id) return;
        const auto key=found->second;
        running.erase(found);
        if(!success)
        {
            retry[key]=Mono::now()+config.probe;
            std::lock_guard lock(mutex);
            ++counts.rejected;
        }
    }
    RoomClient& jobClient()
    {
        const auto found=running.find(currentJob);
        return found!=running.end() && found->second.lane==Lane::Data
            ? client : controlClient;
    }
'''+s[b:]
s=s.replace('        auto received =\n            [self, id, handler]', '        const auto token=currentJob;\n        auto received =\n            [self, id, handler, token]')
s=s.replace('[self, id, handler, result = std::move(result)](', '[self, id, handler, token, result = std::move(result)](')
s=s.replace('                    --self->transports;', '                    JobScope scope(*self, token);\n                    --self->transports;')
s=s.replace('    void enqueue(std::shared_ptr<Action> action)\n    {', '''    void enqueue(std::shared_ptr<Action> action)
    {
        auto completion=std::move(action->complete);
        action->complete=[self=shared_from_this(), token=currentJob, completion=std::move(completion)](bool ok,Status status)
        { JobScope scope(*self,token); completion(ok,status); };
''')
s=s.replace('return client\n', 'return jobClient()\n')
a=s.index('    bool eligible(RoomIdentity id)')
b=s.index('    void schedule(',a)
s=s[:a]+'''    bool eligible(RoomIdentity id, Lane lane=Lane::Control, std::string owner={}, std::uint64_t epoch=0)
    {
        JobKey key{id,std::move(owner),epoch,lane};
        std::size_t count=0;
        for(const auto& [token,job]:running)
        {
            if(job.lane==lane) ++count;
            if(job==key || (lane==Lane::Control && job.lane==lane && job.room==id)) return false;
        }
        if(count >= (lane==Lane::Data ? 2*config.maxInflight : config.maxInflight)) return false;
        const auto found=retry.find(key);
        if(found!=retry.end() && Mono::now()<found->second) return false;
        if(nextToken==UINT64_MAX) return false;
        retry.erase(key);
        currentJob=++nextToken;
        running.emplace(currentJob,std::move(key));
        return true;
    }
'''+s[b:]
s=s.replace('hasTick && eligible(id)', 'hasTick && eligible(id,Lane::Data,route->owner,route->ownerEpoch)')
s=s.replace('return !running.contains(entry.first) &&\n                       !snapshot->directory->find(entry.first) &&\n                       !pending(snapshot->meta, entry.first);', 'return !snapshot->directory->find(entry.first.room) &&\n                       !pending(snapshot->meta, entry.first.room);')
s=s.replace('            probeNodes();','            JobScope scope(*this,0);\n            probeNodes();')
s=s.replace('    RoomClient client;', '    RoomClient client, controlClient, hintClient;')
s=s.replace('    std::map<RoomIdentity, Mono::time_point> retry;\n    std::set<RoomIdentity> running;', '    std::map<JobKey, Mono::time_point> retry;\n    std::map<Token,JobKey> running;\n    Token currentJob{0},nextToken{0};')
s=s.replace('stats.rpcInflight = state->client.inflight();','stats.rpcInflight = state->client.inflight()+state->controlClient.inflight()+state->hintClient.inflight();')
s=s.replace('        state->client.stop();','        state->client.stop();\n        state->controlClient.stop();\n        state->hintClient.stop();')
s=s.replace('            if (retire)\n                work.roomChanges', '            if (retire && (image.managed || work.online->roomMembers(arena::domain::RoomId{before.identity.room}).empty()))\n                work.roomChanges')
s=s.replace('                self->installed[route.identity] = {', '''                const auto snapshot=self->authority.snapshot();
                if(!snapshot || !sameBase(snapshot->directory->find(route.identity),route))
                { self->done(route.identity,true); return; }
                self->installed[route.identity] = {''')
p.write_text(s)