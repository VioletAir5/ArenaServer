void gate()
{

    if (result == 0 && count > 0 && holdCreateSync.load() &&
        std::string_view(path.data(), static_cast<std::size_t>(count))
            .ends_with("/lobby/authority.wal"))
    {
        std::unique_lock lock(lobbySyncMutex);
        std::ifstream journal(link, std::ios::binary | std::ios::ate);
        const auto end = static_cast<std::streamoff>(journal.tellg());
        const auto after = createSyncAfter.load();
        if (end >= 0 && static_cast<std::uint64_t>(end) >= after &&
            static_cast<std::uint64_t>(end) - after <=
                4 * 1024 * 1024)
        {
            journal.seekg(static_cast<std::streamoff>(after));
            std::string bytes(
                static_cast<std::size_t>(end) - after,
                '\0'
            );
            journal.read(
                bytes.data(),
                static_cast<std::streamsize>(bytes.size())
            );
            // The initially empty directory gains its first actual
            // Worker-validated room only in this successful WAL
            // fence.
            if (journal && bytes.find("room-directory/room/") !=
                               std::string::npos)
            {
                holdCreateSync = false;
                createSyncHeld = true;
                lobbySyncChanged.notify_all();
                lobbySyncChanged.wait(
                    lock,
                    [] { return releaseLobbySync; }
                );
            }
        }
    }
}
