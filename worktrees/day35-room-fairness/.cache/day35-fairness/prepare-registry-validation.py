from pathlib import Path
import hashlib,json,difflib
root=Path.cwd();out=root/'.cache/day35-fairness/registry-validation-proposal';out.mkdir(exist_ok=True);changes={};before={}
def save(name,old,new):
 assert old!=new,name
 p=out/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(new);before[name]=hashlib.sha256((root/name).read_bytes()).hexdigest();changes[name]=(old,new)
name='services/lobby/src/OnlineRegistry.cpp';old=(root/name).read_text();s=old
start=s.index('    using Error = RegistryRecoveryError;\n',s.index('OnlineRegistry::restore('));end=s.index('    // Prepare leases off-directory:',start);validation=s[start:end]
validation=validation.replace('!wallNow','!hasWallClock').replace('!kickFactory','!hasKickFactory')
helper='''/** @brief Validates recovery values without constructing leases or invoking hooks. */
std::expected<void, RegistryRecoveryError> validateRegistryCheckpoint(
    const RegistryCheckpoint& checkpoint,
    const OnlineRegistryConfig& config,
    bool hasWallClock,
    bool hasKickFactory
)
{
'''+validation+'''    return {};
}
'''
replacement='''    using Error = RegistryRecoveryError;
    const auto valid = validateRegistryCheckpoint(
        checkpoint, config, bool(wallNow), bool(kickFactory)
    );
    if (!valid)
        return std::unexpected(valid.error());

'''
s=s[:start]+replacement+s[end:]
needle='} // namespace\n\nstruct OnlineRegistry::State';assert s.count(needle)==1;s=s.replace(needle,helper+needle)
needle='std::expected<std::shared_ptr<OnlineRegistry>, RegistryRecoveryError>\nOnlineRegistry::restore('
api='''std::expected<void, RegistryRecoveryError>
OnlineRegistry::validateCheckpoint(
    const RegistryCheckpoint& checkpoint, const OnlineRegistryConfig& config
) noexcept
try
{
    return validateRegistryCheckpoint(checkpoint, config, true, true);
}
catch (const std::bad_alloc&)
{
    return std::unexpected(RegistryRecoveryError::Allocation);
}
catch (const std::length_error&)
{
    return std::unexpected(RegistryRecoveryError::Allocation);
}
catch (...)
{
    return std::unexpected(RegistryRecoveryError::Entry);
}

'''
assert s.count(needle)==1;s=s.replace(needle,api+needle);save(name,old,s)
name='services/lobby/include/lobby/OnlineRegistry.h';old=(root/name).read_text();s=old;needle='''    /** @brief Builds an isolated authority from a complete validated
     * checkpoint.'''
api='''    /** @brief Checks recovery data and configured capacities without building
     * leases, reading clocks, or invoking callbacks. Runtime callback availability
     * is checked separately by restore(). Scratch allocation failures are typed.
     */
    static std::expected<void, RegistryRecoveryError> validateCheckpoint(
        const RegistryCheckpoint&, const OnlineRegistryConfig&
    ) noexcept;
'''
assert s.count(needle)==1;s=s.replace(needle,api+needle);save(name,old,s)
name='services/lobby/src/LobbyAuthority.cpp';old=(root/name).read_text();s=old
start=s.index('        auto queueConfig = config.queue;',s.index('    std::unique_ptr<WorkingState> working('));end=s.index('        candidate->legacyRooms =',start)
s=s[:start]+'''        candidate->queue = makeQueue(
            source ? &source->core.queue : nullptr, candidate->online, aux
        );
'''+s[end:]
needle='''    std::unique_ptr<WorkingState> working('''
helper='''    /** @brief Shares the exact queue restoration configuration and eligibility. */
    std::unique_ptr<service::match::MatchQueue> makeQueue(
        const service::match::QueueCheckpoint* checkpoint,
        std::shared_ptr<OnlineRegistry> registry,
        const std::shared_ptr<WorkingState::Auxiliary>& auxiliary
    )
    {
        auto queueConfig = config.queue;
        queueConfig.ticketIdSource =
            [auxiliary]() -> std::optional<std::uint64_t>
        {
            const auto value = auxiliary->meta.ticket_next();
            if (!value || value > auxiliary->meta.ticket_last() ||
                value >= idCeiling)
                return {};
            auxiliary->meta.set_ticket_next(value + 1);
            return value;
        };
        auto eligibility =
            [registry = std::move(registry)](auto player, auto session)
        {
            const auto current = registry->snapshot(player);
            if (!current || current->sessionId != session || current->roomId)
                return service::match::Availability::Gone;
            return current->presence == Presence::Online
                       ? service::match::Availability::Ready
                       : service::match::Availability::Paused;
        };
        if (!checkpoint)
            return std::make_unique<service::match::MatchQueue>(
                queueConfig, std::move(eligibility)
            );
        auto queue = service::match::MatchQueue::restore(
            *checkpoint, std::move(queueConfig), std::move(eligibility)
        );
        if (!queue)
            throw std::invalid_argument("invalid queue checkpoint");
        return std::move(*queue);
    }
    /** @brief Proves frozen recovery values without constructing a second registry. */
    void validateFrozen(const Snapshot& saved, const WorkingState& candidate)
    {
        auto registryConfig = config.registry;
        registryConfig.now = [auxiliary = candidate.m_aux]
        { return auxiliary->now; };
        if (!OnlineRegistry::validateCheckpoint(saved.core.registry, registryConfig))
            throw std::invalid_argument("invalid registry checkpoint");
        // Queue restoration still checks its complete FSM and accounting rules.
        auto validatedQueue = makeQueue(
            &saved.core.queue, candidate.online, candidate.m_aux
        );
        if (!samePolicy(
                saved.core.rooms.policy,
                emptyLegacy(config.rooms, candidate.now).policy
            ))
            throw std::invalid_argument("passive legacy room policy changed");
        if (!splitLegacyRooms(saved.core.rooms))
            throw std::invalid_argument("invalid passive legacy room checkpoint");
    }
'''
assert s.count(needle)==1;s=s.replace(needle,helper+needle)
needle='''        auto validated = working(result, candidate.m_aux.get());''';assert s.count(needle)==1;s=s.replace(needle,'''        validateFrozen(*result, candidate);''');save(name,old,s)
# Extend the existing hostile checkpoint matrix to exercise both validation users.
name='tests/lobby/OnlineRegistryRecoveryTest.cpp';old=(root/name).read_text();s=old
needle='''        const auto liveBefore = liveEffects->size();
        auto result = service::lobby::OnlineRegistry::restore('''
replace='''        const auto liveBefore = liveEffects->size();
        const auto valid = service::lobby::OnlineRegistry::validateCheckpoint(
            saved, configuration()
        );
        ASSERT_FALSE(valid);
        EXPECT_EQ(valid.error(), expected);
        auto result = service::lobby::OnlineRegistry::restore('''
assert s.count(needle)==1;s=s.replace(needle,replace)
tests='''
TEST_F(
    OnlineRegistryRecoveryTest,
    PureCheckpointValidationPreservesExpiredValuesAndLeavesCallbackChecksToRestore
)
{
    auto alice = login(1), bob = login(2);
    ASSERT_TRUE(online->joinRoom(alice.lease->binding, RoomId{99}));
    ASSERT_TRUE(online->joinRoom(bob.lease->binding, RoomId{99}));
    bob.lease->release();
    wall = 1300;
    steady = 500;
    const auto saved = online->checkpoint();
    const auto before = describe(saved);
    const auto effectsBefore = liveEffects->size();
    rejectClock = true;
    const auto valid = service::lobby::OnlineRegistry::validateCheckpoint(
        saved, configuration()
    );
    EXPECT_TRUE(valid);
    EXPECT_EQ(describe(saved), before);
    EXPECT_EQ(describe(online->checkpoint()), before);
    EXPECT_EQ(liveEffects->size(), effectsBefore);
    unsigned calls = 0;
    auto restored = service::lobby::OnlineRegistry::restore(
        saved, configuration(), wallClock(),
        [&calls](auto) -> std::function<void()>
        {
            ++calls;
            throw std::runtime_error("unavailable callback factory");
        }
    );
    EXPECT_FALSE(restored);
    if (!restored)
        EXPECT_EQ(restored.error(), service::lobby::RegistryRecoveryError::Callback);
    EXPECT_EQ(calls, 1u);
    EXPECT_EQ(liveEffects->size(), effectsBefore);
    rejectClock = false;
    auto limited = configuration();
    limited.maxRoomMembers = 1;
    const auto capacity = service::lobby::OnlineRegistry::validateCheckpoint(saved, limited);
    ASSERT_FALSE(capacity);
    EXPECT_EQ(capacity.error(), service::lobby::RegistryRecoveryError::Capacity);
    limited = configuration();
    limited.now = {};
    const auto configurationError = service::lobby::OnlineRegistry::validateCheckpoint(saved, limited);
    ASSERT_FALSE(configurationError);
    EXPECT_EQ(configurationError.error(), service::lobby::RegistryRecoveryError::Configuration);
}
TEST_F(
    OnlineRegistryRecoveryTest,
    RestoreRetainsCallbackErrorPriorityBeforeLaterMalformedEntry
)
{
    auto alice = login(1), bob = login(2);
    auto saved = online->checkpoint();
    saved.entries[1].snapshot.epoch = saved.entries[0].snapshot.epoch;
    const auto data = service::lobby::OnlineRegistry::validateCheckpoint(saved, configuration());
    ASSERT_FALSE(data);
    EXPECT_EQ(data.error(), service::lobby::RegistryRecoveryError::Identity);
    const auto restored = service::lobby::OnlineRegistry::restore(
        saved, configuration(), wallClock(), {}
    );
    ASSERT_FALSE(restored);
    EXPECT_EQ(restored.error(), service::lobby::RegistryRecoveryError::Callback);
    EXPECT_TRUE(alice.lease->current());
    EXPECT_TRUE(bob.lease->current());
}
'''
s+='\n'+tests;save(name,old,s)
name='tests/lobby/LobbyAuthorityTest.cpp';old=(root/name).read_text();s=old
s+='''
TEST_F(
    LobbyAuthorityTest,
    FrozenValidationRejectsForeignQueuePolicyWithoutPublishing
)
{
    open();
    const auto before = authority->snapshot();
    const auto original = bytes(directory / "authority.wal");
    auto invalid = submit(
        [this](auto& candidate, auto capture)
        {
            auto foreign = config.queue;
            foreign.expansionInterval += 1ms;
            foreign.ticketIdSource = []() -> std::optional<std::uint64_t> { return {}; };
            candidate.queue = std::make_unique<service::match::MatchQueue>(
                std::move(foreign),
                [](auto, auto) { return service::match::Availability::Gone; }
            );
            capture(pong());
        }
    );
    auto result = await(invalid);
    ASSERT_FALSE(result);
    EXPECT_EQ(result.error(), Authority::Error::InvalidState);
    EXPECT_EQ(authority->snapshot(), before);
    EXPECT_EQ(bytes(directory / "authority.wal"), original);
    EXPECT_TRUE(authority->stats().ready);
}
''';save(name,old,s)
patch=''.join(''.join(difflib.unified_diff(a.splitlines(True),b.splitlines(True),fromfile='a/'+name,tofile='b/'+name)) for name,(a,b) in changes.items());(out/'proposal.patch').write_text(patch);(out/'manifest.json').write_text(json.dumps(dict(status='prepared only; waiting root source-write release; not built or tested',before_sha256=before,after_sha256={name:hashlib.sha256((out/name).read_bytes()).hexdigest() for name in changes}),indent=2)+'\n');print(json.dumps({'files':list(changes),'patch':str(out/'proposal.patch')}))