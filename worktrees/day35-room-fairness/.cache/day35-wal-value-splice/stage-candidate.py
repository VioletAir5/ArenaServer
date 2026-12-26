from pathlib import Path
import subprocess
r=Path('/home/wzt/ArenaServer')
w=r/'.cache/worktrees/day35-capacity-plan'
assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=w,text=True).strip()=='f4127aa6b27e04266959b5da5614da15f23a2372'
assert not subprocess.check_output(['git','status','--porcelain'],cwd=w,text=True)
hpp=w/'shared/include/persistence/AtomicJournal.h'
cpp=w/'shared/src/persistence/AtomicJournal.cpp'
authority=w/'services/lobby/src/LobbyAuthority.cpp'
def one(source, old, new):
    assert source.count(old)==1, old
    return source.replace(old,new)
h=one(hpp.read_text(),'        std::array<std::string, 2> unchangedPutKeys{};',
'''        std::array<std::string, 2> unchangedPutKeys{};
        /// Exact key eligible for a smaller append record that reuses
        /// unchanged bytes from the previous committed value.
        std::string splicePutKey;''')
s=cpp.read_text()
s=one(s,'constexpr std::string_view frameMagic = "KVTX";',
'''constexpr std::string_view frameMagic = "KVTX";
constexpr std::string_view spliceFrameMagic = "KVSP";
constexpr std::size_t spliceHeaderBytes = 12;
constexpr std::size_t minimumSpliceSavings = 256;''')
s=one(s,'decode(std::string_view payload)',
'''decode(
    std::string_view payload,
    const AtomicJournal::Snapshot& predecessor,
    std::size_t maxRecordBytes,
    bool spliceFrame
)''')
s=one(s,'    std::set<std::string> seen;\n    for (std::uint32_t index = 0; index < count; ++index)',
'''    std::set<std::string> seen;
    auto remaining = maxRecordBytes - 4;
    bool appliedSplice = false;
    for (std::uint32_t index = 0; index < count; ++index)''')
s=one(s,'        if (tag > 1 || !keyBytes || keyBytes > 256 ||',
'''        if (tag > (spliceFrame ? 2 : 1) || !keyBytes ||
            keyBytes > 256 || 9 + keyBytes > remaining ||''')
s=one(s,'''        std::optional<std::string> value;
        if (tag)
            value.emplace(payload.substr(0, valueBytes));
        payload.remove_prefix(valueBytes);''',
'''        remaining -= 9 + keyBytes;
        const auto encoded = payload.substr(0, valueBytes);
        std::optional<std::string> value;
        if (tag == 2)
        {
            if (appliedSplice || encoded.size() < spliceHeaderBytes)
                return std::nullopt;
            const auto before = predecessor.values.find(key);
            const auto baseBytes = get32(encoded);
            const auto prefix = get32(encoded.substr(4));
            const auto suffix = get32(encoded.substr(8));
            const auto middle = encoded.substr(spliceHeaderBytes);
            if (before == predecessor.values.end() ||
                before->second.size() != baseBytes ||
                prefix > baseBytes || suffix > baseBytes - prefix ||
                prefix > remaining || suffix > remaining - prefix ||
                middle.size() > remaining - prefix - suffix)
                return std::nullopt;
            const auto reconstructed = prefix + suffix + middle.size();
            if (reconstructed <= valueBytes)
                return std::nullopt;
            value.emplace();
            value->reserve(reconstructed);
            value->append(before->second, 0, prefix);
            value->append(middle);
            value->append(before->second, baseBytes - suffix);
            appliedSplice = true;
        }
        else if (tag)
        {
            if (valueBytes > remaining)
                return std::nullopt;
            value.emplace(encoded);
        }
        if (value)
            remaining -= value->size();
        payload.remove_prefix(valueBytes);''')
s=one(s,'    if (!payload.empty())\n        return std::nullopt;\n    return result;',
'''    if (!payload.empty() || appliedSplice != spliceFrame)
        return std::nullopt;
    return result;''')
s=one(s,'std::string encode(\n',
'''struct ValueSplice
{
    const AtomicJournal::Mutation* mutation;
    std::uint32_t baseBytes, prefix, suffix;
    std::string_view middle;
};

/** @brief Builds at most one replacement range against the actual
 * serial predecessor. Views borrow from the admitted mutation set. */
std::optional<ValueSplice> chooseSplice(
    const std::vector<AtomicJournal::Mutation>& mutations,
    const AtomicJournal::Snapshot& predecessor,
    const std::string& key
)
{
    if (key.empty())
        return std::nullopt;
    const auto mutation = std::find_if(
        mutations.begin(), mutations.end(),
        [&](const auto& item) { return item.key == key; }
    );
    if (mutation == mutations.end() || !mutation->value ||
        mutation->value->size() < spliceHeaderBytes + minimumSpliceSavings)
        return std::nullopt;
    const auto before = predecessor.values.find(key);
    if (before == predecessor.values.end())
        return std::nullopt;

    const std::string_view oldValue = before->second;
    const std::string_view newValue = *mutation->value;
    auto [prefixEnd, ignored] = std::mismatch(
        oldValue.begin(), oldValue.end(), newValue.begin(), newValue.end()
    );
    const auto prefix = static_cast<std::size_t>(prefixEnd - oldValue.begin());
    const auto oldTail = oldValue.substr(prefix);
    const auto newTail = newValue.substr(prefix);
    auto [suffixEnd, ignoredTail] = std::mismatch(
        oldTail.rbegin(), oldTail.rend(), newTail.rbegin(), newTail.rend()
    );
    const auto suffix = static_cast<std::size_t>(suffixEnd - oldTail.rbegin());
    if (prefix + suffix < spliceHeaderBytes + minimumSpliceSavings)
        return std::nullopt;
    return ValueSplice{
        &*mutation, static_cast<std::uint32_t>(oldValue.size()),
        static_cast<std::uint32_t>(prefix), static_cast<std::uint32_t>(suffix),
        newTail.substr(0, newTail.size() - suffix)
    };
}

std::string encode(
''')
s=one(s,'    std::size_t bytes\n)\n{\n    std::string result;\n    result.reserve(bytes);',
'''    std::size_t bytes,
    std::optional<ValueSplice> splice = std::nullopt
)
{
    std::string result;
    if (splice)
        bytes -= splice->mutation->value->size() - spliceHeaderBytes -
                 splice->middle.size();
    result.reserve(bytes);''')
s=one(s,'''        result.push_back(mutation.value ? 1 : 0);
        put32(''',
'''        if (splice && splice->mutation == &mutation)
        {
            result.push_back(2);
            put32(result, static_cast<std::uint32_t>(mutation.key.size()));
            put32(result, static_cast<std::uint32_t>(
                spliceHeaderBytes + splice->middle.size()
            ));
            result += mutation.key;
            put32(result, splice->baseBytes);
            put32(result, splice->prefix);
            put32(result, splice->suffix);
            result += splice->middle;
            continue;
        }
        result.push_back(mutation.value ? 1 : 0);
        put32(''')
s=one(s,'''std::string frame(std::uint64_t revision, std::string_view payload)
{
    std::string result(frameMagic);''',
'''std::string frame(
    std::uint64_t revision, std::string_view payload, bool splice = false
)
{
    std::string result(splice ? spliceFrameMagic : frameMagic);''')
s=one(s,'        for (const auto& key : config.unchangedPutKeys)',
'''        if (config.splicePutKey.size() > 256 ||
            config.splicePutKey.capacity() > 256)
            throw std::invalid_argument("invalid splice Put key");
        for (const auto& key : config.unchangedPutKeys)''') if s.count('        for (const auto& key : config.unchangedPutKeys)')==1 else one(s,
'''        for (const auto& key : config.unchangedPutKeys)
            if (key.size()''',
'''        if (config.splicePutKey.size() > 256 ||
            config.splicePutKey.capacity() > 256)
            throw std::invalid_argument("invalid splice Put key");
        for (const auto& key : config.unchangedPutKeys)
            if (key.size()''')
loc=s.index('            if (bytes.substr(')
end=s.index('            if (remaining < frameHeaderBytes)',loc)
assert 'frameMagic' in s[loc:end]
s=s[:loc]+'''            const auto magic = std::string_view(bytes).substr(0, frameMagic.size());
            const auto canSplice = !checkpointFrames && spliceFrameMagic.starts_with(magic);
            if (!frameMagic.starts_with(magic) && !canSplice)
                invalidJournal();
'''+s[end:]
s=one(s,'            const auto mutations = decode(bytes);',
'''            const auto mutations = decode(
                bytes, *current, config.maxRecordBytes, canSplice
            );''')
s=one(s,'''        const auto bytes = frame(
            next->revision,
            encode(next->m_writes, encoded)
        );''',
'''        const auto splice = chooseSplice(
            next->m_writes, *current, config.splicePutKey
        );
        const auto bytes = frame(
            next->revision,
            encode(next->m_writes, encoded, splice),
            splice.has_value()
        );''')
a=one(authority.read_text(),'''                std::string(metadataKey)};
            auto opened =''','''                std::string(metadataKey)};
            journalConfig.splicePutKey = metadataKey;
            auto opened =''')
for file,new in [(hpp,h),(cpp,s),(authority,a)]:
    file.write_text(new)
subprocess.run(['/usr/bin/clang-format-14','--style=file:'+str(r/'.clang-format'),'-i',str(hpp),str(cpp),str(authority)],check=True)
subprocess.run(['git','diff','--check'],cwd=w,check=True)
