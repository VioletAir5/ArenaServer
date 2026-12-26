from pathlib import Path
import json,hashlib
root=Path.cwd();cache=root/'.cache/room-delta'
p=root/'shared/include/persistence/AtomicJournal.h';s=p.read_text();a=s.index('        /** @brief Verifies the exact published whole-keyspace');b=s.index('        bool verifiesNamespaceTransition(',a);block=s[a:b];s=s[:a]+s[b:];a=s.index('        bool verifiesNamespaceTransition(');b=s.index('        ) const noexcept;',a)+len('        ) const noexcept;');s=s[:b]+'\n'+block+s[b:];p.write_text(s)
p=root/'tests/lobby/LobbyAuthorityTest.cpp';s=p.read_text();s=s.replace('#include <random>','#include <random>\n#include <set>\n#include <boost/crc.hpp>',1);needle='struct Pending\n';idx=s.index(needle);insert='''std::set<std::string> lastWalKeys(const std::filesystem::path& path)
{
    const auto file = bytes(path);
    std::string_view data(file);
    const auto number = [](std::string_view value)
    {
        if (value.size() < 4) throw std::runtime_error("short WAL number");
        std::uint32_t result = 0;
        for (unsigned char c : value.substr(0, 4)) result = (result << 8) | c;
        return result;
    };
    const auto crc = [](std::string_view value)
    {
        boost::crc_32_type result;
        result.process_bytes(value.data(), value.size());
        return result.checksum();
    };
    if (data.size() < 16 || data.substr(0, 8) != "ARLOBBY1" ||
        number(data.substr(8)) != 1 || crc(data.substr(0, 12)) != number(data.substr(12)))
        throw std::runtime_error("unexpected test WAL header");
    data.remove_prefix(16);
    std::set<std::string> keys;
    while (!data.empty())
    {
        if (data.size() < 24 || data.substr(0, 4) != "KVTX" ||
            crc(data.substr(0, 20)) != number(data.substr(20)))
            throw std::runtime_error("invalid test WAL frame");
        const auto length = number(data.substr(4));
        if (length > data.size() - 24) throw std::runtime_error("short test WAL frame");
        auto payload = data.substr(24, length);
        if (crc(payload) != number(data.substr(16))) throw std::runtime_error("test WAL CRC mismatch");
        const auto count = number(payload);
        payload.remove_prefix(4);
        if (!count || count > 65536) throw std::runtime_error("invalid test WAL count");
        keys.clear();
        for (std::uint32_t i = 0; i < count; ++i)
        {
            if (payload.size() < 9) throw std::runtime_error("short test WAL mutation");
            const auto tag = static_cast<unsigned char>(payload[0]);
            const auto key = number(payload.substr(1)), value = number(payload.substr(5));
            payload.remove_prefix(9);
            if (tag > 1 || !key || key > 256 || (!tag && value) ||
                key > payload.size() || value > payload.size() - key ||
                !keys.emplace(payload.substr(0, key)).second)
                throw std::runtime_error("invalid test WAL mutation");
            payload.remove_prefix(key + value);
        }
        if (!payload.empty()) throw std::runtime_error("trailing test WAL payload");
        data.remove_prefix(24 + length);
    }
    return keys;
}

''';s=s[:idx]+insert+s[idx:]
needle='TEST_F(LobbyAuthorityTest, RoomOnlyEntryCannotAdmitPublicIngress)';idx=s.index(needle);insert='''TEST_F(LobbyAuthorityTest, RoomOnlyPruneDoesNotRewriteUnchangedDomain)
{
    open();
    const auto id = manual();
    authority->requestTick();
    ASSERT_TRUE(until([&]
    {
        const auto view = authority->snapshot();
        const auto* route = view->directory->find(id);
        return route && !route->inbox.empty();
    }));
    auto applied = applyAcceptedCutoff(id);
    ASSERT_TRUE(await(applied));
    const auto before = authority->snapshot();
    ASSERT_FALSE(before->directory->find(id)->receipts.empty());
    milliseconds = 11001;
    Pending pending{std::make_shared<std::optional<Result>>(), {}};
    auto admitted = authority->submitRooms(
        {1, 1024},
        [id](const auto&, auto, auto)
        { return Authority::RoomDelta{{RoomPruneReceipts{id}}, pong()}; },
        Authority::Clock::now() + 3s,
        [result = pending.result](Result value)
        { result->emplace(std::move(value)); }
    );
    ASSERT_TRUE(admitted);
    auto pruned = await(pending);
    ASSERT_TRUE(pruned);
    EXPECT_TRUE(pruned->committed->directory->find(id)->receipts.empty());
    EXPECT_EQ(pruned->committed->revision, before->revision + 1);
    const auto keys = lastWalKeys(directory / "authority.wal");
    EXPECT_FALSE(keys.contains("authority/core"));
    EXPECT_FALSE(keys.contains("authority/meta"));
    EXPECT_TRUE(std::any_of(keys.begin(), keys.end(), [](const auto& key)
        { return key.starts_with("room-directory/"); }));
}

''';s=s[:idx]+insert+s[idx:];p.write_text(s)
# Copy only the newly reviewed proof header and test additions into the
# already prepared GREEN cache; no source mtime-preserving copy is used.
for name in ('shared/include/persistence/AtomicJournal.h','tests/lobby/LobbyAuthorityTest.cpp'):
 (cache/'green'/name).write_bytes((root/name).read_bytes())
print('RED contains3actualAuthority cases and3wholeProof cases; docblocks separated')