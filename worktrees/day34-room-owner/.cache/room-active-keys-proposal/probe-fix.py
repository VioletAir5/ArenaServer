from pathlib import Path
p=Path('services/lobby/src/RoomCoordinator.cpp');s=p.read_text()
replacements=[('''        std::string worker;
        Mono::time_point due{};''','''        std::string worker;
        /// Only a positive probe from this discovery version qualifies.
        std::uint64_t version{0};
        Mono::time_point due{};'''),('''    std::optional<std::string> worker(std::string_view node) const
    {''','''    std::uint64_t runtimeVersion() const noexcept
    {
        return config.client.runtime
                   ? config.client.runtime->snapshot()->version()
                   : 1;
    }
    std::optional<std::string> worker(std::string_view node) const
    {'''),('''        if (found == health.end() || !found->second.ready)
            return {};''','''        if (found == health.end() || !found->second.ready ||
            found->second.version != runtimeVersion())
            return {};'''),('''        auto snapshot = authority.snapshot();
        std::size_t healthy = 0;''','''        auto snapshot = authority.snapshot();
        const auto version = runtimeVersion();
        std::size_t healthy = 0;'''),('''        counts.healthyWorkers = healthy;
        counts.stopping = stopping.load();''','''        counts.healthyWorkers = healthy;
        countsVersion = version;
        counts.stopping = stopping.load();'''),('''    void probeNodes()
    {
        const auto nodes = configured();''','''    void probeNodes()
    {
        const auto version = runtimeVersion();
        const auto nodes = configured();'''),('''                [self = shared_from_this(), node](auto result)
                {
                    const auto found = self->health.find(node);''','''                [self = shared_from_this(), node, version](auto result)
                {
                    const auto found = self->health.find(node);'''),('''                    state.ready = result && result->ready();
                    if (state.ready)
                        state.worker = result->worker_id();''','''                    state.ready = result && result->ready() &&
                                  version == self->runtimeVersion();
                    state.version = state.ready ? version : 0;
                    if (state.ready)
                        state.worker = result->worker_id();'''),('''    mutable std::mutex mutex;
    Stats counts;''','''    mutable std::mutex mutex;
    /// Guards the published statistics' discovery provenance with counts.
    std::uint64_t countsVersion{0};
    Stats counts;'''),('''    stats.ready = stats.ready && !stats.stopping;
    return stats;''','''    if (state->countsVersion != state->runtimeVersion())
    {
        stats.healthyWorkers = 0;
        stats.ready = false;
    }
    stats.ready = stats.ready && !stats.stopping;
    return stats;''')]
for old,new in replacements:
 assert s.count(old)==1,old
 s=s.replace(old,new)
p.write_text(s)