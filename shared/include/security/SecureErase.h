/** @file
 * @brief Erases owned credential buffers before releasing or
 * retaining storage.
 */
#pragma once

#include <cstddef>
#include <span>
#include <string>

namespace arena::security
{
/** @brief Prevents dead-store elimination of writes to a byte buffer.
 */
inline void eraseSecret(std::span<char> value) noexcept
{
    volatile char* bytes = value.data();
    for (std::size_t index = 0; index < value.size(); ++index)
        bytes[index] = 0;
}

/** @brief Erases the current string bytes and clears the string. */
inline void eraseSecret(std::string& value) noexcept
{
    eraseSecret(std::span(value));
    value.clear();
}
} // namespace arena::security