from pathlib import Path
p=Path('services/lobby/src/LobbyService.cpp');s=p.read_text()
needle='''std::int64_t nanos(Clock::time_point time)'''
assert needle in s;s=s.replace(needle,'''/** @brief Gives static endpoints a nonzero identity and discovery probes their captured version. */
std::uint64_t runtimeVersion(const std::shared_ptr<arena::runtime::ConfigStore>& runtime) noexcept
{
    return runtime ? runtime->snapshot()->version() : 1;
}
/** @brief Accepts a positive observation only for the current complete discovery view. */
bool readyForRuntime(const std::atomic<std::uint64_t>& observed,
    const std::shared_ptr<arena::runtime::ConfigStore>& runtime) noexcept
{
    return observed.load(std::memory_order_acquire) == runtimeVersion(runtime);
}
std::int64_t nanos(Clock::time_point time)''',1)
old='''    std::atomic<bool> stopping{false}, stopped{false}, fatal{false},
        authReady{false}, storageReady{false};'''
new='''    std::atomic<bool> stopping{false}, stopped{false}, fatal{false};
    /// One atomic value publishes result and configuration identity together; zero rejects readiness.
    std::atomic<std::uint64_t> authReadyVersion{0}, storageReadyVersion{0};'''
assert old in s;s=s.replace(old,new,1)
s=s.replace('''        authProbe = true;
        ++background;''','''        authProbe = true;
        const auto version = runtimeVersion(config.auth.runtime);
        ++background;''',1)
s=s.replace('''                [self = shared_from_this()](auto result)
                {
                    self->authReady = result.has_value();''','''                [self = shared_from_this(), version](auto result)
                {
                    self->authReadyVersion.store(result ? version : 0, std::memory_order_release);''',1)
s=s.replace('''            authReady = false;''','''            authReadyVersion.store(0, std::memory_order_release);''',1)
s=s.replace('''        storageProbe = true;
        ++background;''','''        storageProbe = true;
        const auto version = runtimeVersion(config.storage.runtime);
        ++background;''',1)
s=s.replace('''                [self = shared_from_this()](auto result)
                {
                    self->storageReady = result.has_value();''','''                [self = shared_from_this(), version](auto result)
                {
                    self->storageReadyVersion.store(result ? version : 0, std::memory_order_release);''',1)
s=s.replace('''            storageReady = false;''','''            storageReadyVersion.store(0, std::memory_order_release);''',1)
s=s.replace('''!storageReady.load()''','''!readyForRuntime(storageReadyVersion, config.storage.runtime)''')
s=s.replace('''m_state->authReady.load()''','''readyForRuntime(m_state->authReadyVersion, m_state->config.auth.runtime)''')
s=s.replace('''m_state->storageReady.load()''','''readyForRuntime(m_state->storageReadyVersion, m_state->config.storage.runtime)''')
assert 'authReady =' not in s and 'storageReady =' not in s
p.write_text(s)