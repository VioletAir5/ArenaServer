from pathlib import Path
import json,hashlib
root=Path.cwd();cache=root/'.cache/room-delta';green=cache/'green'
manifest=json.loads((cache/'base-manifest.json').read_text())
red={}
for name in manifest['source']:
 data=(root/name).read_bytes();p=cache/'red'/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(data);red[name]=hashlib.sha256(data).hexdigest();p=green/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(data)
(cache/'red-manifest.json').write_text(json.dumps(dict(base=manifest['commit'],stage='formatted slow adapter; no compilation/test yet',source=red),indent=2)+'\n')
p=green/'services/lobby/include/lobby/LobbyAuthority.h';s=p.read_text();needle='    struct Snapshot\n    {\n';insert='''    struct Snapshot
    {
    private:
        struct DomainBacking;
        friend struct State;
        explicit Snapshot(std::shared_ptr<const DomainBacking>);
        // Declared before the public references that borrow this owner.
        std::shared_ptr<const DomainBacking> m_domain;

    public:
        Snapshot(const Snapshot&);
        Snapshot(Snapshot&&) noexcept;
        Snapshot& operator=(const Snapshot&) = delete;
        Snapshot& operator=(Snapshot&&) = delete;
''';assert s.count(needle)==1;s=s.replace(needle,insert)
s=s.replace('        CoreCheckpoint core;\n','        const CoreCheckpoint& core;\n',1).replace('        arena::lobby_meta::Metadata meta;\n','        const arena::lobby_meta::Metadata& meta;\n',1);p.write_text(s)
p=green/'services/lobby/src/LobbyAuthority.cpp';s=p.read_text();needle='struct LobbyAuthority::WorkingState::Auxiliary\n';idx=s.index(needle);insert='''struct LobbyAuthority::Snapshot::DomainBacking
{
    CoreCheckpoint core;
    arena::lobby_meta::Metadata meta;
    std::string encodedCore, encodedMeta;
};
LobbyAuthority::Snapshot::Snapshot(
    std::shared_ptr<const DomainBacking> domain
)
    : m_domain(std::move(domain))
    , core(m_domain->core)
    , meta(m_domain->meta)
{
}
LobbyAuthority::Snapshot::Snapshot(const Snapshot& other)
    : m_domain(other.m_domain)
    , revision(other.revision)
    , core(m_domain->core)
    , meta(m_domain->meta)
    , directory(other.directory)
    , roomImages(other.roomImages)
{
}
LobbyAuthority::Snapshot::Snapshot(Snapshot&& other) noexcept
    : m_domain(other.m_domain)
    , revision(other.revision)
    , core(m_domain->core)
    , meta(m_domain->meta)
    , directory(std::move(other.directory))
    , roomImages(std::move(other.roomImages))
{
    // Moving a view must not orphan its readable domain references.
}

''';s=s[:idx]+insert+s[idx:]
needle='    struct Batch\n';idx=s.index(needle);insert='''    struct FrozenSnapshot
    {
        // Mutable ownership exists only while this unexposed candidate
        // is being validated/encoded. encode() seals it before admission.
        std::shared_ptr<Snapshot::DomainBacking> domain;
        std::shared_ptr<Snapshot> snapshot;
    };
    static std::shared_ptr<Snapshot> makeSnapshot(
        std::shared_ptr<const Snapshot::DomainBacking> domain
    )
    {
        return std::shared_ptr<Snapshot>(new Snapshot(std::move(domain)));
    }
''';s=s[:idx]+insert+s[idx:]
# Preserve the complete existing full-candidate validation, changing only
# owner-local construction and the final private mutable ownership handle.
a=s.index('    std::shared_ptr<Snapshot> freeze(');b=s.index('    std::vector<AtomicJournal::Mutation>\n    encode(',a);part=s[a:b]
part=part.replace('    std::shared_ptr<Snapshot> freeze(', '    FrozenSnapshot freeze(',1)
assert part.count('        auto result = std::make_shared<Snapshot>();')==1
part=part.replace('        auto result = std::make_shared<Snapshot>();','        auto domain = std::make_shared<Snapshot::DomainBacking>();\n        auto result = makeSnapshot(domain);')
part=part.replace('result->core','domain->core').replace('result->meta','domain->meta')
assert part.count('        return result;')==1;part=part.replace('        return result;','        return {std::move(domain), std::move(result)};')
s=s[:a]+part+s[b:]
a=s.index('    std::vector<AtomicJournal::Mutation>\n    encode(');b=s.index('    void admit(',a);part=s[a:b]
part=part.replace('encode(const Snapshot& next, WorkingState* candidate)','encode(FrozenSnapshot& frozen, WorkingState* candidate)')
part=part.replace('    {\n        auto core = encodeCoreCheckpoint(next.core);','    {\n        const auto& next = *frozen.snapshot;\n        auto core = encodeCoreCheckpoint(next.core);',1)
part=part.replace('        std::vector<AtomicJournal::Mutation> mutations;','        frozen.domain->encodedCore = *core;\n        frozen.domain->encodedMeta = metadata;\n        std::vector<AtomicJournal::Mutation> mutations;',1)
part=part.replace('        return mutations;','        frozen.domain.reset(); // No mutable backing survives admission.\n        return mutations;',1);s=s[:a]+part+s[b:]
# Full transact and first bootstrap remain the same algorithms, now sealing
# the shared backing before the candidate snapshot may enter a WAL Batch.
s=s.replace('            auto next = freeze(\n','            auto frozenView = freeze(\n',1)
s=s.replace('            auto mutations = encode(*next, candidate.get());','            auto mutations = encode(frozenView, candidate.get());\n            auto next = std::move(frozenView.snapshot);',1)
s=s.replace('                auto snapshot = freeze(\n','                auto frozenView = freeze(\n',1)
s=s.replace('                auto mutations = encode(*snapshot, candidate.get());','                auto mutations = encode(frozenView, candidate.get());\n                auto snapshot = std::move(frozenView.snapshot);',1)
old='''            auto decoded = decodeCoreCheckpoint(core->second);
            auto snapshot = std::make_shared<Snapshot>();
            snapshot->revision = durable->revision;
            if (!decoded ||
                !snapshot->meta.ParseFromString(metadata->second))'''
new='''            auto decoded = decodeCoreCheckpoint(core->second);
            auto domain = std::make_shared<Snapshot::DomainBacking>();
            auto snapshot = makeSnapshot(domain);
            snapshot->revision = durable->revision;
            if (!decoded ||
                !domain->meta.ParseFromString(metadata->second))'''
assert old in s;s=s.replace(old,new)
s=s.replace('            snapshot->core = std::move(*decoded);','            domain->core = std::move(*decoded);\n            domain->encodedCore = core->second;\n            domain->encodedMeta = metadata->second;',1)
needle='''            validated.reset();
            if (!stopping.load())''';assert needle in s;s=s.replace(needle,'''            validated.reset();
            domain.reset(); // Recovery validation precedes immutable publication.
            if (!stopping.load())''',1)
p.write_text(s)
print('cache-only GREEN private domain construction prepared; RED source unchanged')