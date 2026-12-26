from pathlib import Path
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day34-room-owner')
p=root/'services/lobby/src/DurableStateStore.cpp';s=p.read_text()
s=s.replace('constexpr std::size_t frameHeaderBytes = 24;','constexpr std::size_t frameHeaderBytes = 24;\nconstexpr std::size_t checkpointHeaderBytes = 28;\nconstexpr std::string_view checkpointMagic = "ARLOBBY2";')
anchor='/** @brief Canonical payloads reject duplicate keys, ambiguous tags'
snippet=r'''/** @brief Records the revision and mandatory checkpoint frame count.
 * A partial checkpoint is corruption; only later append tails may be cut.
 */
std::string checkpointHeader(std::uint64_t revision, std::uint32_t frames)
{
    std::string result(checkpointMagic);
    put32(result, 2);
    put64(result, revision);
    put32(result, frames);
    put32(result, checksum(result));
    return result;
}

'''
assert anchor in s;s=s.replace(anchor,snippet+anchor)
anchor='/** @brief Charges detached data and a conservative map-node overhead.'
snippet=r'''/** @brief Bounds each checkpoint frame by the same admission limit as
 * normal mutations. The immutable image is prepared before touching disk.
 */
std::optional<std::string> checkpoint(
    const DurableStateStore::Snapshot& snapshot,
    const DurableStateStore::Config& config,
    std::size_t appendBytes
)
{
    std::vector<DurableStateStore::Mutation> chunk;
    std::vector<std::string> frames;
    std::size_t encoded = 4, total = checkpointHeaderBytes;
    const auto flush = [&]() -> bool
    {
        if (chunk.empty())
            return true;
        auto bytes = frame(snapshot.revision, encode(chunk));
        if (bytes.size() > config.maxBytes - total)
            return false;
        total += bytes.size();
        frames.push_back(std::move(bytes));
        chunk.clear();
        encoded = 4;
        return true;
    };
    for (const auto& [key, value] : snapshot.values)
    {
        const auto charge = 9 + key.size() + value.size();
        if (charge > config.maxRecordBytes - 4)
            return std::nullopt;
        if ((charge > config.maxRecordBytes - encoded || chunk.size() == 65536) &&
            !flush())
            return std::nullopt;
        chunk.push_back({key, value});
        encoded += charge;
    }
    if (!flush() || appendBytes > config.maxBytes - total)
        return std::nullopt;
    auto result = checkpointHeader(
        snapshot.revision, static_cast<std::uint32_t>(frames.size())
    );
    result.reserve(total);
    for (const auto& bytes : frames)
        result += bytes;
    return result;
}

'''
assert anchor in s;s=s.replace(anchor,snippet+anchor)
old=r'''        if (!readAll(journal.get(), bytes, 0) || bytes != header())
            invalidJournal();
        auto current = std::make_shared<Snapshot>();
        std::size_t offset = fileHeaderBytes;
        bool tail = false;'''
new=r'''        if (!readAll(journal.get(), bytes, 0))
            invalidJournal();
        auto current = std::make_shared<Snapshot>();
        std::size_t offset = fileHeaderBytes;
        std::uint32_t checkpointFrames = 0;
        std::set<std::string> checkpointKeys;
        if (bytes != header())
        {
            if (bytes.substr(0, 8) != checkpointMagic || size < checkpointHeaderBytes)
                invalidJournal();
            bytes.assign(checkpointHeaderBytes, '\0');
            if (!readAll(journal.get(), bytes, 0) ||
                get32(std::string_view(bytes).substr(8)) != 2 ||
                checksum(std::string_view(bytes).substr(0, 24)) !=
                    get32(std::string_view(bytes).substr(24)))
                invalidJournal();
            current->revision = get64(std::string_view(bytes).substr(12));
            checkpointFrames = get32(std::string_view(bytes).substr(20));
            if (!current->revision || checkpointFrames > config.maxKeys)
                invalidJournal();
            offset = checkpointHeaderBytes;
        }
        bool tail = false;'''
# Raw replacement needs one escaped nul in C++ literal.
new=new.replace("'\\0'","'\0'")
assert old in s;s=s.replace(old,new)
old=r'''            if (remaining < frameHeaderBytes)
            {
                tail = true;
                break;
            }'''
new=r'''            if (remaining < frameHeaderBytes)
            {
                if (checkpointFrames)
                    invalidJournal();
                tail = true;
                break;
            }'''
assert old in s;s=s.replace(old,new)
old=r'''            if (!length || length > config.maxRecordBytes ||
                current->revision ==
                    std::numeric_limits<std::uint64_t>::max() ||
                revision != current->revision + 1)
                invalidJournal();'''
new=r'''            if (!length || length > config.maxRecordBytes ||
                (checkpointFrames
                     ? revision != current->revision
                     : (current->revision ==
                            std::numeric_limits<std::uint64_t>::max() ||
                        revision != current->revision + 1)))
                invalidJournal();'''
assert old in s;s=s.replace(old,new)
old=r'''            if (length > remaining - frameHeaderBytes)
            {
                tail = true;
                break;
            }'''
new=r'''            if (length > remaining - frameHeaderBytes)
            {
                if (checkpointFrames)
                    invalidJournal();
                tail = true;
                break;
            }'''
assert old in s;s=s.replace(old,new)
old=r'''            const auto mutations = decode(bytes);
            if (!mutations || !apply(*current, *mutations, config))
                invalidJournal();
            current->revision = revision;
            offset += frameHeaderBytes + length;
        }
        const auto after = inspect(journal.get());'''
new=r'''            const auto mutations = decode(bytes);
            if (!mutations)
                invalidJournal();
            if (checkpointFrames)
            {
                for (const auto& mutation : *mutations)
                    if (!mutation.value || !checkpointKeys.insert(mutation.key).second)
                        invalidJournal();
                --checkpointFrames;
            }
            if (!apply(*current, *mutations, config))
                invalidJournal();
            current->revision = revision;
            offset += frameHeaderBytes + length;
        }
        if (checkpointFrames)
            invalidJournal();
        const auto after = inspect(journal.get());'''
assert old in s;s=s.replace(old,new)
anchor='    Result process(const Job& job)\n'
snippet=r'''    /** @brief Replaces only an acknowledged prefix on the disk owner.
     * The separate lock file fences both inodes. Sync-before-rename and
     * directory sync make recovery choose a complete old or new prefix.
     */
    bool replaceJournal(std::string_view bytes)
    {
        FileDescriptor replacement(::openat(
            directory.get(), ".authority.compact",
            O_RDWR | O_CREAT | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK, 0600
        ));
        try
        {
            inspect(replacement.get());
        }
        catch (...)
        {
            return false;
        }
        if (::ftruncate(replacement.get(), 0) != 0 ||
            !writeAll(replacement.get(), bytes, 0) ||
            !syncFile(replacement.get()) ||
            ::renameat(directory.get(), ".authority.compact",
                       directory.get(), "authority.wal") != 0 ||
            !syncDirectory(directory.get()))
            return false;
        journal = std::move(replacement);
        std::lock_guard gate(mutex);
        counts.fileBytes = bytes.size();
        ++counts.compactions;
        return true;
    }

    Result uncertain()
    {
        std::lock_guard gate(mutex);
        ++counts.ioFailures;
        counts.poisoned = true;
        counts.accepting = false;
        stopping = true;
        return std::unexpected(Error::OutcomeUnknown);
    }

'''
assert anchor in s;s=s.replace(anchor,snippet+anchor)
old=r'''        if (bytes.size() > config.maxBytes - offset)
            return std::unexpected(Error::Capacity);
        if (!writeAll(journal.get(), bytes, offset) ||
            !syncFile(journal.get()))
        {
            std::lock_guard gate(mutex);
            ++counts.ioFailures;
            counts.poisoned = true;
            counts.accepting = false;
            stopping = true;
            return std::unexpected(Error::OutcomeUnknown);
        }'''
new=r'''        if (bytes.size() > config.maxBytes - offset)
        {
            const auto image = checkpoint(*current, config, bytes.size());
            if (!image)
                return std::unexpected(Error::Capacity);
            if (!replaceJournal(*image))
                return uncertain();
            offset = image->size();
        }
        if (!writeAll(journal.get(), bytes, offset) ||
            !syncFile(journal.get()))
            return uncertain();'''
assert old in s;s=s.replace(old,new);p.write_text(s)
p=root/'services/lobby/include/lobby/DurableStateStore.h';s=p.read_text();s=s.replace('        std::uint64_t committed{0};','        std::uint64_t committed{0};\n        /// Complete checkpoint replacements; logical revision is unchanged.\n        std::uint64_t compactions{0};')
s=s.replace('/// Maximum complete journal size, including its file header.','/// Maximum canonical journal size, including checkpoint frames.\n        /// Overwritten history is compacted before this bound is reached.')
p.write_text(s)
p=root/'tests/lobby/DurableStateStoreTest.cpp';s=p.read_text()
s=s.replace('        old = owner.store->snapshot();\n        for (std::uint64_t revision = 2;', '        ASSERT_TRUE(owner.commit(2, {{"stable", std::string(80, \'c\')}}));\n        old = owner.store->snapshot();\n        for (std::uint64_t revision = 3;')
s=s.replace('        const auto stale = owner.commit(2, {{"left", "stale"}});','        EXPECT_GT(owner.store->stats().compactions, 0);\n        const auto stale = owner.commit(2, {{"left", "stale"}});')
s=s.replace('ASSERT_TRUE(owner.commit(0, {{"a", "1"}}));\n    ASSERT_TRUE(owner.commit(1, {{"b", "2"}}));','ASSERT_TRUE(owner.commit(0, {{"a", "12345678"}}));\n    ASSERT_TRUE(owner.commit(1, {{"b", "12345678"}}));')
s=s.replace('const auto full = owner.commit(2, {{"c", "3"}});','const auto full = owner.commit(2, {{"c", "12345678"}});')
# --wrap=renameat is enabled only for this binary; later crash tests arm it.
idx='namespace service::lobby\n{'
s=s.replace(idx,'extern "C" int __real_renameat(int, const char*, int, const char*);\nextern "C" int __wrap_renameat(int a, const char* b, int c, const char* d)\n{\n    return __real_renameat(a, b, c, d);\n}\n\n'+idx,1)
p.write_text(s)
print('implemented checksummed chunked checkpoint replacement; format1 read compatibility retained')
