from pathlib import Path
h=Path('shared/include/persistence/AtomicJournal.h');s=h.read_text()
s=s.replace('#include <optional>','#include <optional>\n#include <span>',1).replace('#include <string>','#include <string>\n#include <string_view>\n#include <utility>',1)
s=s.replace('''class AtomicJournal final
{
public:''','''class AtomicJournal final
{
    struct State;
public:''',1)
old='''        std::map<std::string, std::string> values;
    };'''
new='''        std::map<std::string, std::string> values;

        Snapshot() = default;
        Snapshot(std::uint64_t initialRevision, std::map<std::string, std::string> initialValues)
            : revision(initialRevision), values(std::move(initialValues)) {}
        /** @brief Verifies the complete result of one namespace transition.
         * @param[in] base Exact published predecessor, not a copied revision.
         * @param[in] prefix Nonempty binary namespace prefix.
         * @param[in] expected Sorted, unique mutations belonging to the prefix.
         * Unmentioned keys must remain unchanged. Unrelated namespaces and
         * same-value writes are permitted. The identical snapshot verifies
         * only an empty expected batch; recovered views have no predecessor.
         * Checking costs depend on this write set, not retained history.
         */
        bool verifiesNamespaceTransition(const Snapshot& base, std::string_view prefix,
            std::span<const Mutation> expected) const noexcept;
    private:
        friend struct AtomicJournal::State;
        /// Weak provenance never retains an unbounded chain of old snapshots.
        std::weak_ptr<const Snapshot> m_predecessor;
        /// Moved before I/O; retained capacity is bounded by maxPendingBytes.
        std::vector<Mutation> m_writes;
    };'''
assert old in s;s=s.replace(old,new,1)
s=s.replace('''        /// Bounds detached state copies independently of journal
        /// growth.''','''        /// Bounds detached key/value copies independently of journal
        /// growth. The transition proof separately retains at most
        /// maxPendingBytes of admitted mutation capacity.''',1)
s=s.replace('''private:
    struct State;
    /// The worker and queued owner deliveries''','''private:
    /// The worker and queued owner deliveries''',1)
h.write_text(s)
p=Path('shared/src/persistence/AtomicJournal.cpp');s=p.read_text()
s=s.replace('''    Result process(const Job& job)''','''    Result process(Job& job)''',1)
s=s.replace('''        auto next = std::make_shared<Snapshot>(*current);''','''        // Copy only values: a previous transition proof is not part of state.
        auto next = std::make_shared<Snapshot>(current->revision, current->values);''',1)
anchor='''        const auto bytes = frame(next->revision, payload);
        std::size_t offset;'''
new='''        const auto bytes = frame(next->revision, payload);
        // Own the exact admitted write set before any physical I/O. Publication
        // after fdatasync performs no allocation and creates no strong history.
        next->m_predecessor = current;
        next->m_writes = std::move(job.mutations);
        std::size_t offset;'''
assert anchor in s;s=s.replace(anchor,new,1)
# Define the proof operation before the public constructor, outside State.
anchor='''AtomicJournal::AtomicJournal('''
i=s.index(anchor)
code='''bool AtomicJournal::Snapshot::verifiesNamespaceTransition(
    const Snapshot& base, std::string_view prefix, std::span<const Mutation> expected) const noexcept
{
    if (prefix.empty())
        return false;
    if (this == &base)
        return expected.empty();
    if (base.revision == std::numeric_limits<std::uint64_t>::max() ||
        revision != base.revision + 1 || m_predecessor.lock().get() != &base)
        return false;
    for (std::size_t i = 0; i < expected.size(); ++i)
    {
        const auto& mutation = expected[i];
        if (!mutation.key.starts_with(prefix) ||
            (i && !(expected[i - 1].key < mutation.key)))
            return false;
        const auto value = values.find(mutation.key);
        if (mutation.value ? value == values.end() || value->second != *mutation.value
                           : value != values.end())
            return false;
    }
    for (const auto& actual : m_writes)
    {
        if (!actual.key.starts_with(prefix))
            continue;
        const auto planned = std::lower_bound(expected.begin(), expected.end(), actual.key,
            [](const auto& mutation, const auto& key) { return mutation.key < key; });
        if (planned != expected.end() && planned->key == actual.key)
        {
            if (actual.value != planned->value)
                return false;
        }
        else
        {
            const auto before = base.values.find(actual.key);
            if (actual.value ? before == base.values.end() || before->second != *actual.value
                             : before != base.values.end())
                return false;
        }
    }
    return true;
}

'''
s=s[:i]+code+s[i:];p.write_text(s)
print('Journal transition provenance implemented; builds and failure-path tests pending')