exec(open('.cache/normal-check/day56-movement-core-edit.py').read().split("\nedit('services/room/include")[0])

edit('shared/proto/runtime_config.proto',
    ('  repeated Node nodes = 4;\n', '''  repeated Node nodes = 4;
  // Share of new Lobby room incarnations using the movement budget.
  optional uint32 room_movement_percent = 5;
'''))

edit('shared/include/runtime/RuntimeConfig.h',
    ('''    /** @brief Returns the immutable canonical node order. */''',
     '''    /** @brief Returns the optional rollout for newly reserved rooms. */
    std::optional<std::uint32_t> roomMovementPercent() const noexcept
    {
        return m_roomMovementPercent;
    }
    /** @brief Returns the immutable canonical node order. */'''),
    ('''    /// Sorted by logical service and stable node identity.''',
     '''    /// Percentage used by Lobby when this version overrides startup.
    std::optional<std::uint32_t> m_roomMovementPercent;
    /// Sorted by logical service and stable node identity.'''))

edit('shared/src/runtime/RuntimeConfig.cpp',
    ('#include <cerrno>\n', '#include <cerrno>\n#include <cmath>\n'),
    ('bool strictBooleans(std::string_view json)',
     'bool strictJsonKinds(std::string_view json)'),
    ('''    const auto nodes = document.fields().find("nodes");''',
     '''    for (const auto* name : {"roomMovementPercent", "room_movement_percent"})
    {
        const auto field = document.fields().find(name);
        if (field == document.fields().end())
            continue;
        const auto& value = field->second;
        const auto percent = value.number_value();
        if (value.kind_case() != google::protobuf::Value::kNumberValue ||
            !(percent >= 0 && percent <= 100 && std::trunc(percent) == percent))
            return false;
    }
    const auto nodes = document.fields().find("nodes");'''),
    ('uniqueMembers(tree) && strictBooleans(json)',
     'uniqueMembers(tree) && strictJsonKinds(json)'),
    ('    result->m_drainGraceMs = document.drain_grace_ms();',
     '''    result->m_drainGraceMs = document.drain_grace_ms();
    if (document.has_room_movement_percent())
        result->m_roomMovementPercent = document.room_movement_percent();'''),
    ('/** @brief Retains JSON boolean kinds before older protobuf parsers\n * coerce strings. */',
     '/** @brief Checks JSON token kinds before protobuf can coerce strings. */'))

edit('shared/runtime/config.py',
    ('    nodes: tuple[Node, ...]\n', '    nodes: tuple[Node, ...]\n    room_movement_percent: int | None = None\n'),
    ('''                or self.nodes != tuple(sorted(self.nodes, key=lambda node:(node.service,node.id)))):''',
     '''                or self.nodes != tuple(sorted(self.nodes, key=lambda node:(node.service,node.id)))
                or (self.room_movement_percent is not None
                    and (type(self.room_movement_percent) is not int
                         or not 0 <= self.room_movement_percent <= 100))):'''),
    ('''            message = protocol.message('arena.runtime.config.RuntimeConfig')()''',
     '''            for name in ('roomMovementPercent', 'room_movement_percent'):
                if name in document:
                    percent = document[name]
                    if (type(percent) not in (int, float) or not 0 <= percent <= 100
                            or int(percent) != percent):
                        raise ConfigError('invalid')
            message = protocol.message('arena.runtime.config.RuntimeConfig')()'''),
    ('''                       tuple(sorted(nodes,key=lambda node:(node.service,node.id))))''',
     '''                       tuple(sorted(nodes,key=lambda node:(node.service,node.id))),
                       message.room_movement_percent if message.HasField('room_movement_percent') else None)'''))

edit('services/lobby/include/lobby/LobbyAuthority.h',
    ('''namespace arena::internal_rpc
{''', '''namespace arena::runtime
{
class ConfigStore;
}

namespace arena::internal_rpc
{'''),
    ('''        std::uint32_t roomMovementPercent{0};
        RoomDirectoryLimits''',
     '''        std::uint32_t roomMovementPercent{0};
        /// Published runtime documents may override the startup percentage.
        std::shared_ptr<arena::runtime::ConfigStore> runtime;
        std::uint32_t currentRoomMovementPercent() const noexcept;
        RoomDirectoryLimits'''))

edit('services/lobby/src/LobbyAuthority.cpp',
    ('#include "lobby/LobbyAuthority.h"\n', '#include "lobby/LobbyAuthority.h"\n#include "runtime/RuntimeConfig.h"\n'),
    ('''        const auto pairs = candidate.queue->advance(candidate.now);
        for (const auto& pair : pairs)''',
     '''        const auto pairs = candidate.queue->advance(candidate.now);
        const auto movementPercent = pairs.empty()
            ? 0 : config.currentRoomMovementPercent();
        for (const auto& pair : pairs)'''),
    ('                pending->incarnation(), config.roomMovementPercent',
     '                pending->incarnation(), movementPercent'),
    ('std::uint32_t LobbyAuthority::roomMovementBurst(',
     '''std::uint32_t LobbyAuthority::Config::currentRoomMovementPercent() const noexcept
{
    if (runtime)
        return runtime->snapshot()->roomMovementPercent().value_or(roomMovementPercent);
    return roomMovementPercent;
}

std::uint32_t LobbyAuthority::roomMovementBurst('''))

edit('services/lobby/src/LobbyService.cpp',
    ('    const auto movementPercent = config.authority.roomMovementPercent;',
     '''    const auto movementPercent =
        job->kind == Job::Kind::Execute &&
            job->execute.message().has_room_join_request()
        ? config.authority.currentRoomMovementPercent()
        : 0;'''))

edit('services/lobby/app/main.cpp',
    ('    config.authority.roomMovementPercent = startupSetting(',
     '    config.authority.runtime = store;\n    config.authority.roomMovementPercent = startupSetting('))
