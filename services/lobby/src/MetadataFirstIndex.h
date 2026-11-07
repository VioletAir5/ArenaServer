/** @file
 * @brief Indexes immutable metadata validation rows without nodes.
 */
#pragma once

#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <tuple>
#include <vector>

namespace service::lobby::detail
{
/** @brief Builds one validation-local first-occurrence index.
 * @tparam Value Immutable checkpoint row type.
 */
template <class Value> class MetadataFirstIndex
{
    struct Row
    {
        /// Lookup key copied from the source row.
        std::uint64_t first;
        /// Original position preserves first-match semantics.
        std::size_t ordinal;
        /// Borrowed source row, valid only during validation.
        const Value* second;
    };
    using Iterator = typename std::vector<Row>::const_iterator;

public:
    /** @brief Indexes source rows without changing their order.
     * @param[in] values Immutable source rows.
     * @param[in] key Extracts the lookup key.
     */
    template <class Key>
    MetadataFirstIndex(const std::vector<Value>& values, Key key)
    {
        m_rows.reserve(values.size());
        for (const auto& value : values)
            m_rows.push_back({key(value), m_rows.size(), &value});
        std::sort(
            m_rows.begin(),
            m_rows.end(),
            [](const auto& left, const auto& right)
            {
                return std::tie(left.first, left.ordinal) <
                       std::tie(right.first, right.ordinal);
            }
        );
    }
    /** @brief Finds the first original row for a key.
     * @param[in] key Exact lookup key.
     */
    Iterator find(std::uint64_t key) const noexcept
    {
        const auto found = std::lower_bound(
            m_rows.begin(),
            m_rows.end(),
            key,
            [](const auto& row, auto wanted)
            { return row.first < wanted; }
        );
        return found != m_rows.end() && found->first == key
                   ? found
                   : m_rows.end();
    }
    /** @brief Returns the missing-row sentinel. */
    Iterator end() const noexcept
    {
        return m_rows.end();
    }

private:
    /// Owned contiguous index; borrowed rows never escape validation.
    std::vector<Row> m_rows;
};
} // namespace service::lobby::detail
