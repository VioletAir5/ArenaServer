/** @file
 * @brief Bounds receipt lookups while visiting swap-removed selectors
 * once.
 */
#pragma once
#include <cstddef>
#include <optional>

namespace service::lobby::detail
{
/** @brief Keeps one serialized sweep over the audit's dense awaiting
 * list. */
class HotReceiptSweep final
{
public:
    /** @brief Restarts from zero when publication or WAL admission
     * changes. */
    void begin(std::size_t count) noexcept
    {
        // A removed selector moves the unvisited tail into the
        // current position.
        cursor_ = 0;
        remaining_ = count;
    }
    bool pending() const noexcept
    {
        return remaining_ != 0;
    }
    std::optional<std::size_t> next(std::size_t count) noexcept
    {
        if (!remaining_ || !count)
            return std::nullopt;
        cursor_ %= count;
        --remaining_;
        return cursor_;
    }
    /** @brief Revisits a swapped-in tail, or advances past a pending
     * selector. */
    void observed(std::size_t before, std::size_t after) noexcept
    {
        if (before == after)
            ++cursor_;
    }

private:
    std::size_t cursor_{0}, remaining_{0};
};
} // namespace service::lobby::detail
