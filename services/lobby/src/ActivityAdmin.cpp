/** @file
 * @brief Binds GM authentication, approval, audit and publication to
 * one durable decision.
 */
#include "lobby/ActivityAdmin.h"

#include <array>
#include <stdexcept>
#include <utility>

#include <boost/asio/strand.hpp>
#include <openssl/sha.h>

#include "ActivityAdminReply.h"
#include "lobby/ActivityConfig.h"
#include "persistence/AtomicJournal.h"
#include "security/SecureErase.h"

namespace service::lobby
{
namespace
{
namespace dto = arena::lobby::activity;
namespace rpc = arena::rpc;
using Journal = arena::persistence::AtomicJournal;
using Server = arena::internal_rpc::Server;
using Snapshot = ActivityPublisher::Snapshot;
using namespace std::chrono_literals;

constexpr std::string_view stateKey = "catalog";
constexpr auto approvalTtl = 5min;

std::chrono::sys_seconds wallNow()
{
    return std::chrono::floor<std::chrono::seconds>(
        std::chrono::system_clock::now()
    );
}

template <class Message>
std::optional<Message>
read(const Journal::Snapshot& state, std::string_view key)
{
    const auto found = state.values.find(key);
    if (found == state.values.end())
        return {};
    Message record;
    if (!record.ParseFromString(found->second))
        throw std::runtime_error("invalid activity journal record");
    return record;
}

void encodeWindow(const ActivityWindow& entry, dto::Window& wire)
{
    wire.set_id(entry.id);
    wire.set_start_unix_seconds(entry.start.time_since_epoch().count()
    );
    wire.set_end_unix_seconds(entry.end.time_since_epoch().count());
    wire.set_reward_units(entry.rewardUnits);
    wire.set_max_grants(entry.maxGrants);
    wire.set_budget(entry.budget);
    wire.set_enabled(entry.enabled);
}

void encodeCatalog(const ActivityConfig& catalog, dto::Catalog& wire)
{
    wire.set_schema(ActivityConfig::supportedSchema);
    wire.set_version(catalog.version());
    for (const auto& entry : catalog.activities())
        encodeWindow(entry, *wire.add_windows());
}

bool knownFields(const google::protobuf::Message& value)
{
    return value.GetReflection()->GetUnknownFields(value).empty();
}

ActivityConfig::Ptr decodeCatalog(const dto::Catalog& wire)
{
    if (!knownFields(wire) ||
        static_cast<std::size_t>(wire.windows_size()) >
            ActivityConfig::maxActivities)
        return {};
    std::vector<ActivityWindow> windows;
    windows.reserve(wire.windows_size());
    for (const auto& item : wire.windows())
    {
        if (!knownFields(item))
            return {};
        windows.push_back(
            {item.id(),
             std::chrono::sys_seconds(
                 std::chrono::seconds(item.start_unix_seconds())
             ),
             std::chrono::sys_seconds(
                 std::chrono::seconds(item.end_unix_seconds())
             ),
             item.reward_units(),
             item.max_grants(),
             item.budget(),
             item.enabled()}
        );
    }
    return ActivityConfig::prepare(
               wire.schema(),
               wire.version(),
               std::move(windows)
    )
        .value_or(nullptr);
}

Snapshot recover(const Journal::Snapshot& saved)
{
    const auto state = read<dto::State>(saved, stateKey);
    if (!state)
    {
        auto initial = ActivityConfig::prepare(
                           ActivityConfig::supportedSchema,
                           1,
                           {}
        )
                           .value();
        return std::make_shared<const PublishedActivityConfig>(
            PublishedActivityConfig{1, std::move(initial), {}, 1}
        );
    }
    auto current = decodeCatalog(state->current());
    auto previous = state->has_previous()
                        ? decodeCatalog(state->previous())
                        : nullptr;
    if (state->epoch() < 2 || state->epoch() > saved.revision ||
        !current || state->version_fence() < current->version() ||
        (state->has_previous() &&
         (!previous || previous->version() >= current->version() ||
          state->version_fence() != current->version())))
        throw std::runtime_error("invalid activity journal catalog");
    return std::make_shared<const PublishedActivityConfig>(
        PublishedActivityConfig{
            state->epoch(),
            std::move(current),
            std::move(previous),
            state->version_fence()}
    );
}

std::string encodeState(const PublishedActivityConfig& current)
{
    dto::State wire;
    wire.set_epoch(current.epoch);
    wire.set_version_fence(current.versionFence);
    encodeCatalog(*current.config, *wire.mutable_current());
    if (current.previous)
        encodeCatalog(*current.previous, *wire.mutable_previous());
    return wire.SerializeAsString();
}

dto::Result resultOf(const PublishedActivityConfig& publication)
{
    dto::Result result;
    result.set_epoch(publication.epoch);
    result.set_version(publication.config->version());
    return result;
}

std::string commandDigest(
    const dto::Command& command, const ActivityConfig::Ptr& catalog
)
{
    // Normalize the validated window order before binding an approval
    // or receipt.
    auto canonical = command;
    if (catalog)
    {
        auto& publish = *canonical.mutable_publish();
        publish.Clear();
        encodeCatalog(*catalog, publish);
    }
    const auto bytes = canonical.SerializeAsString();
    std::array<unsigned char, SHA256_DIGEST_LENGTH> hash{};
    if (!SHA256(
            reinterpret_cast<const unsigned char*>(bytes.data()),
            bytes.size(),
            hash.data()
        ))
        throw std::runtime_error("activity command digest failed");
    return {reinterpret_cast<const char*>(hash.data()), hash.size()};
}
} // namespace

class ActivityAdmin final
    : public std::enable_shared_from_this<ActivityAdmin>
{
public:
    ActivityAdmin(
        boost::asio::any_io_executor executor,
        const std::filesystem::path& directory
    )
        : journal(
              std::move(executor),
              Journal::Config{
                  .directory = directory,
                  .maxPending = 1,
                  .maxKeys = 16384}
          )
        , publisher(recover(*journal.snapshot()))
    {
    }

    void
    query(const dto::Query& input, const Server::Completion& complete)
    {
        if (!knownFields(input))
        {
            complete(activityReply(rpc::INVALID_ARGUMENT));
            return;
        }
        const auto current = publisher.snapshot();
        std::optional<dto::Window> window;
        if (const auto entry = current->config->active(
                input.activity_id(),
                wallNow()
            ))
            encodeWindow(*entry, window.emplace());
        complete(activityReply(
            rpc::OK,
            current->epoch,
            current->config->version(),
            false,
            window ? &*window : nullptr
        ));
    }

    void command(
        std::string_view actor,
        const dto::Command& input,
        bool decoded,
        bool approval,
        const Server::Completion& complete
    )
    {
        const auto before = publisher.snapshot();
        const auto saved = journal.snapshot();
        const auto now = wallNow();
        const auto id = std::to_string(input.id());
        const auto approvalKey = "approval/" + id;
        const auto receiptKey = "receipt/" + id;
        std::vector<Journal::Mutation> changes;
        std::string digest;
        Snapshot after;
        auto result = resultOf(*before);
        const auto decision = [&]() -> rpc::Status
        {
            const auto
                authorized = approval
                                 ? ActivityAdminServer::approverId
                                 : ActivityAdminServer::operatorId;
            if (actor != authorized)
                return rpc::UNAUTHENTICATED;
            if (!decoded || !knownFields(input) || !input.id() ||
                !input.expected_epoch())
                return rpc::INVALID_ARGUMENT;
            const auto catalog = input.has_publish()
                                     ? decodeCatalog(input.publish())
                                     : nullptr;
            if (input.has_publish() ? !catalog : !input.rollback())
                return rpc::INVALID_ARGUMENT;
            digest = commandDigest(input, catalog);
            const auto grant = read<dto::Approval>(
                *saved,
                approvalKey
            );
            const auto receipt = read<dto::Receipt>(
                *saved,
                receiptKey
            );
            if ((grant && grant->digest() != digest) ||
                (receipt && receipt->digest() != digest))
                return rpc::CONFLICT;

            if (approval)
            {
                dto::Approval next;
                next.set_digest(digest);
                next.set_expires_at_unix_seconds(
                    (now + approvalTtl).time_since_epoch().count()
                );
                changes.push_back(
                    {approvalKey, next.SerializeAsString()}
                );
                return rpc::OK;
            }
            if (!grant || grant->expires_at_unix_seconds() <=
                              now.time_since_epoch().count())
                return rpc::UNAUTHENTICATED;
            if (receipt)
            {
                if (!receipt->result().epoch() ||
                    receipt->result().epoch() > before->epoch ||
                    !receipt->result().version() ||
                    receipt->result().replayed())
                    return rpc::UNAVAILABLE;
                result = receipt->result();
                result.set_replayed(true);
                return rpc::OK;
            }

            auto staged = input.has_publish()
                              ? ActivityPublisher::stagePublish(
                                    before,
                                    input.expected_epoch(),
                                    catalog
                                )
                              : ActivityPublisher::stageRollback(
                                    before,
                                    input.expected_epoch()
                                );
            if (!staged)
                return rpc::CONFLICT;
            after = std::move(*staged);
            result = resultOf(*after);
            dto::Receipt committed;
            committed.set_digest(digest);
            *committed.mutable_result() = result;
            changes.push_back(
                {receiptKey, committed.SerializeAsString()}
            );
            changes.push_back(
                {std::string(stateKey), encodeState(*after)}
            );
            return rpc::OK;
        }();

        dto::Audit audit;
        audit.set_revision(saved->revision + 1);
        audit.set_command_id(input.id());
        audit.set_actor(std::string(actor));
        audit.set_approval(approval);
        audit.set_action(input.action_case());
        audit.set_digest(digest);
        audit.set_status(decision);
        audit.set_epoch_before(before->epoch);
        audit.set_epoch_after(after ? after->epoch : before->epoch);
        audit.set_content_version(result.version());
        audit.set_replayed(result.replayed());
        audit.set_timestamp_unix_seconds(now.time_since_epoch().count(
        ));
        changes.push_back(
            {"audit/" + std::to_string(audit.revision()),
             audit.SerializeAsString()}
        );

        auto response = activityReply(
            decision,
            result.epoch(),
            result.version(),
            result.replayed()
        );
        if (!journal.commit(
                saved->revision,
                std::move(changes),
                [self = shared_from_this(),
                 before,
                 after,
                 complete,
                 response = std::move(response)](auto durable) mutable
                {
                    if (!durable)
                    {
                        complete(activityReply(
                            durable.error() ==
                                    Journal::Error::OutcomeUnknown
                                ? rpc::OUTCOME_UNKNOWN
                                : rpc::UNAVAILABLE
                        ));
                        return;
                    }
                    // The listener holds its only active command slot
                    // through this callback.
                    if (after &&
                        !self->publisher.install(before, after))
                    {
                        self->journal.stop();
                        complete(activityReply(rpc::OUTCOME_UNKNOWN));
                        return;
                    }
                    complete(std::move(response));
                }
            ))
            complete(activityReply(rpc::UNAVAILABLE));
    }

    /// Single writer with bounded durable approvals, receipts and
    /// audit events.
    Journal journal;

private:
    /// Readers observe only the catalog installed after durable
    /// acknowledgement.
    ActivityPublisher publisher;
};

ActivityAdminServer::ActivityAdminServer(
    boost::asio::any_io_executor executor, Config config
)
{
    struct Erase
    {
        Config& config;
        ~Erase()
        {
            arena::security::eraseSecret(config.operatorToken);
            arena::security::eraseSecret(config.approverToken);
        }
    } erase{config};
    if (config.directory.empty() ||
        config.operatorToken == config.approverToken ||
        config.operatorToken.size() < 32 ||
        config.operatorToken.size() > 256 ||
        config.approverToken.size() < 32 ||
        config.approverToken.size() > 256)
        throw std::invalid_argument(
            "invalid Lobby GM credential or journal settings"
        );

    // Keep journal delivery and native handler admission on the same
    // owner.
    auto ownerExecutor = boost::asio::make_strand(std::move(executor)
    );
    m_owner = std::make_shared<ActivityAdmin>(
        ownerExecutor,
        config.directory
    );
    Server::Config native;
    native.service = serviceId;
    native.endpoint.port(config.port);
    native.callerTokens.emplace(
        operatorId,
        std::move(config.operatorToken)
    );
    native.callerTokens.emplace(
        approverId,
        std::move(config.approverToken)
    );
    native.maxPeers = 16;
    native.maxActive = 1;
    native.maxFrame = 16 * 1024;
    native.maxBudget = 5000ms;
    native.strictRequestWire = true;
    native.diagnostics = std::move(config.diagnostics);
    Server::Handlers handlers;
    handlers.emplace(
        "lobby.activity.status",
        [owner = m_owner](auto request, auto, auto complete)
        {
            dto::Query input;
            if (input.ParseFromString(request.payload()))
                owner->query(input, complete);
            else
                complete(activityReply(rpc::INVALID_ARGUMENT));
            return Server::Cancellation{};
        }
    );
    handlers.emplace(
        "lobby.activity.approve",
        [owner = m_owner](auto request, auto, auto complete)
        {
            dto::Command input;
            const bool decoded = input.ParseFromString(
                request.payload()
            );
            owner->command(
                request.caller_service(),
                input,
                decoded,
                true,
                complete
            );
            return Server::Cancellation{};
        }
    );
    handlers.emplace(
        "lobby.activity.execute",
        [owner = m_owner](auto request, auto, auto complete)
        {
            dto::Command input;
            const bool decoded = input.ParseFromString(
                request.payload()
            );
            owner->command(
                request.caller_service(),
                input,
                decoded,
                false,
                complete
            );
            return Server::Cancellation{};
        }
    );
    m_server = std::make_unique<Server>(
        std::move(ownerExecutor),
        std::move(native),
        std::move(handlers)
    );
}

ActivityAdminServer::~ActivityAdminServer() noexcept
{
    try
    {
        stop();
    }
    catch (...)
    {
    }
}

std::uint16_t ActivityAdminServer::port() const noexcept
{
    return m_server->port();
}

void ActivityAdminServer::stop(std::chrono::milliseconds grace)
{
    m_server->stop(grace);
    m_owner->journal.stop();
}

bool ActivityAdminServer::stopped() const noexcept
{
    return m_server->stats().stopped &&
           m_owner->journal.stats().closed;
}
} // namespace service::lobby
