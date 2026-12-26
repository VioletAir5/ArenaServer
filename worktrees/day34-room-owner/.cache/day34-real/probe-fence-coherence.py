from pathlib import Path
p=Path('services/lobby/src/LobbyService.cpp');s=p.read_text();old='''LobbyService::Stats LobbyService::stats() const noexcept
{
    Stats result;''';new='''LobbyService::Stats LobbyService::stats() const noexcept
{
    const auto authVersion = runtimeVersion(m_state->config.auth.runtime);
    const auto storageVersion = runtimeVersion(m_state->config.storage.runtime);
    const auto roomVersion = runtimeVersion(m_state->config.rooms.runtime);
    Stats result;''';assert old in s;s=s.replace(old,new,1)
old='''                       readyForRuntime(
                           m_state->authReadyVersion,
                           m_state->config.auth.runtime
                       ) &&
                       readyForRuntime(
                           m_state->storageReadyVersion,
                           m_state->config.storage.runtime
                       ) &&''';new='''                       m_state->authReadyVersion.load(std::memory_order_acquire) == authVersion &&
                       m_state->storageReadyVersion.load(std::memory_order_acquire) == storageVersion &&''';assert old in s;s=s.replace(old,new,1)
old='''                           snapshot->meta.ticket_last();
    }
    return result;
}
} // namespace service::lobby''';new='''                           snapshot->meta.ticket_last();
    }
    // Monotonic versions prevent a reload between independent dependency reads
    // from combining successful observations belonging to different views.
    result.ready = result.ready &&
                   authVersion == runtimeVersion(m_state->config.auth.runtime) &&
                   storageVersion == runtimeVersion(m_state->config.storage.runtime) &&
                   roomVersion == runtimeVersion(m_state->config.rooms.runtime);
    return result;
}
} // namespace service::lobby''';assert old in s;s=s.replace(old,new,1);p.write_text(s)