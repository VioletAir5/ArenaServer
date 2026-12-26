from pathlib import Path
p=Path('/home/wzt/ArenaServer/services/gateway/app/main.cpp');s=p.read_text()
s=s.replace('#include "net/RoomService.h"','#include "net/RoomService.h"\n#include "net/PersistentStorage.h"')
s=s.replace('    std::shared_ptr<RoomService> rooms;', '    std::shared_ptr<RoomService> rooms;\n    std::shared_ptr<PersistentStorage> persistence;')
a='''        onlineConfig.grace = std::chrono::milliseconds(grace);'''
b='''        if (std::getenv("ARENA_STORAGE_PORT") &&
            (protocol != "handshake" || !std::getenv("ARENA_JWT_KEY")))
            throw std::invalid_argument("Storage requires authenticated handshake mode");
        onlineConfig.grace = std::chrono::milliseconds(grace);'''
assert a in s;s=s.replace(a,b)
start=s.index('                std::shared_ptr<const service::auth::PasswordAccounts>')
end=s.index('                service::auth::JwtConfig jwt;',start)
old=s[start:end].replace('                auto passwords =', '                passwords =')
new='''                std::shared_ptr<const service::auth::LoginAuthenticator> passwords;
                AsyncPasswordLogin asyncPasswords;
                DurableSettlementLookup durableLookup;
                if (std::getenv("ARENA_STORAGE_PORT"))
                {
                    const auto* token = std::getenv("ARENA_INTERNAL_TOKEN");
                    const auto* spool = std::getenv("ARENA_SETTLEMENT_SPOOL_DIR");
                    if (!token || !spool || !*spool)
                        throw std::invalid_argument("Storage requires a credential and private spool");
                    PersistentStorageConfig config;
                    config.endpoint = {boost::asio::ip::address_v4::loopback(),
                        listenerPort("ARENA_STORAGE_PORT", 7105)};
                    config.serviceToken = token;
                    config.spoolDirectory = spool;
                    config.idBlockSize = static_cast<std::uint32_t>(
                        boundedLimit("ARENA_STORAGE_ID_BLOCK", 128, 1024));
                    config.rpcTimeout = std::chrono::milliseconds(
                        boundedLimit("ARENA_STORAGE_TIMEOUT_MS", 1000, 30000));
                    config.maxResultAttempts = static_cast<std::uint32_t>(
                        boundedLimit("ARENA_SETTLEMENT_MAX_ATTEMPTS", 8, 64));
                    persistence = std::make_shared<PersistentStorage>(std::move(config));
                    if (!persistence->prime(std::chrono::seconds(5)))
                        throw std::runtime_error("Storage startup is unavailable");
                    asyncPasswords = [weak = std::weak_ptr<PersistentStorage>(persistence)](
                        std::string account, std::string password,
                        std::chrono::steady_clock::time_point deadline,
                        std::string correlation, PasswordLoginCompletion complete)
                        -> std::expected<std::function<void()>, service::auth::AuthError>
                    {
                        if (const auto storage = weak.lock())
                            return storage->authenticate(std::move(account), std::move(password),
                                deadline, std::move(correlation), std::move(complete));
                        return std::unexpected(service::auth::AuthError::Unavailable);
                    };
                    durableLookup = [weak = std::weak_ptr<PersistentStorage>(persistence)](
                        arena::domain::PlayerId player, std::uint64_t match,
                        ConnectionClock::time_point deadline, std::string correlation,
                        RoomService::SettlementCompletion complete)
                        -> std::expected<std::function<void()>, ErrorCode>
                    {
                        if (const auto storage = weak.lock())
                            return storage->settlement(player, match, deadline,
                                std::move(correlation), std::move(complete));
                        return std::unexpected(arena::protocol::ERR_UNAVAILABLE);
                    };
                }
                else
                {
'''+old+'''                }
'''
s=s[:start]+new+s[end:]
a='''                service::match::QueueConfig matchConfig;'''
b='''                service::match::QueueConfig matchConfig;
                if (persistence)
                    matchConfig.ticketIdSource = [weak = std::weak_ptr<PersistentStorage>(persistence)]
                    {
                        const auto storage = weak.lock();
                        return storage ? storage->takeTicketId() : std::nullopt;
                    };'''
assert a in s;s=s.replace(a,b)
a='''                RoomServiceConfig roomConfig;'''
b='''                RoomServiceConfig roomConfig;
                if (persistence)
                    roomConfig.persistSettlement = [weak = std::weak_ptr<PersistentStorage>(persistence)](
                        const ManagedRoom& allocation, const RoomSettlement& result,
                        std::function<void(bool)> complete)
                    {
                        const auto storage = weak.lock();
                        return storage && storage->save(allocation, result, std::move(complete));
                    };'''
assert a in s;s=s.replace(a,b)
a='''                    [](arena::domain::PlayerId)
                        -> std::optional<std::uint32_t>
                    {
                        // Every player starts with a provisional
                        // server rating until a persistent rating
                        // adapter is configured.
                        return 1500;
                    },'''
b='''                    [storage = persistence](arena::domain::PlayerId player)
                        -> std::optional<std::uint32_t>
                    {
                        return storage ? storage->rating(player) : std::optional<std::uint32_t>{1500};
                    },'''
assert a in s;s=s.replace(a,b)
a='''                    matcher,
                    rooms
                );'''
b='''                    matcher,
                    rooms,
                    std::move(asyncPasswords),
                    std::move(durableLookup)
                );'''
assert a in s;s=s.replace(a,b)
# Stop the independent adapter while every captured management executor is alive.
s=s.replace('''        printAdmission(*admission);
        return 0;''','''        if (persistence)
            persistence->stop();
        printAdmission(*admission);
        return 0;''')
s=s.replace('''    printAdmission(*admission);
    if (protocol == "handshake")''','''    if (persistence)
    {
        persistence->stop();
        const auto metrics = persistence->metrics();
        std::cerr << "STORAGE_COUNTS auth_active=" << metrics.authActive
                  << " work_pending=" << metrics.workPending
                  << " committed=" << metrics.resultsCommitted
                  << " failed=" << metrics.failedResults
                  << " spool_files=" << metrics.spoolFiles
                  << " spool_bytes=" << metrics.spoolBytes << '\\n';
    }
    printAdmission(*admission);
    if (protocol == "handshake")''')
p.write_text(s)