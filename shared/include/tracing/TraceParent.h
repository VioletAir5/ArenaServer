/** @file
 * @brief Parses and owns a bounded W3C version 00 traceparent value.
 */
#pragma once

#include <algorithm>
#include <array>
#include <cstddef>
#include <optional>
#include <string_view>

#include <openssl/rand.h>

namespace arena::tracing
{
class TraceParent;
/** @brief Reads exactly 55 lowercase version 00 bytes without
 * allocation.
 * @param[in] value Complete wire value, without header whitespace.
 * @return No value for malformed data or an all-zero trace/parent ID.
 * Unknown flag bits are preserved, never interpreted as a sampling
 * rule.
 */
inline std::optional<TraceParent>
parseTraceParent(std::string_view value) noexcept;
/** @brief Generates fresh nonzero 128-bit trace and 64-bit parent
 * IDs.
 * @param[in] sampled Sets only the sampled flag on this fresh root.
 * @return No value on RNG failure or an all-zero generated ID. No
 * retry, key, payload, logging or process-local correlation is
 * involved.
 */
inline std::optional<TraceParent> makeTraceParent(bool sampled
) noexcept;

/** @brief Owns one validated traceparent; copies never borrow wire
 * input. This value forwards context only. It does not create a child
 * span, maintain tracestate or export tracing data.
 */
class TraceParent final
{
public:
    /** @brief Borrows the complete 55-byte value until this owner
     * changes. */
    std::string_view view() const noexcept
    {
        return {m_value.data(), m_value.size()};
    }
    /** @brief Borrows the 32 lowercase hexadecimal trace ID bytes. */
    std::string_view traceId() const noexcept
    {
        return {m_value.data() + 3, 32};
    }
    /** @brief Borrows the 16 lowercase hexadecimal parent ID bytes.
     */
    std::string_view parentId() const noexcept
    {
        return {m_value.data() + 36, 16};
    }

    bool operator==(const TraceParent&) const = default;

private:
    TraceParent() = default;
    friend std::optional<TraceParent>
        parseTraceParent(std::string_view) noexcept;
    /// Fixed validated spelling, with no terminator or heap
    /// allocation.
    std::array<char, 55> m_value{};
};

inline std::optional<TraceParent>
parseTraceParent(std::string_view value) noexcept
{
    if (value.size() != 55 || value.substr(0, 3) != "00-" ||
        value[35] != '-' || value[52] != '-')
        return std::nullopt;
    bool traceNonzero = false, parentNonzero = false;
    for (std::size_t index = 3; index < value.size(); ++index)
    {
        if (index == 35 || index == 52)
            continue;
        const auto byte = value[index];
        if (!((byte >= '0' && byte <= '9') ||
              (byte >= 'a' && byte <= 'f')))
            return std::nullopt;
        if (index < 35)
            traceNonzero = traceNonzero || byte != '0';
        else if (index < 52)
            parentNonzero = parentNonzero || byte != '0';
    }
    if (!traceNonzero || !parentNonzero)
        return std::nullopt;
    TraceParent result;
    std::copy(value.begin(), value.end(), result.m_value.begin());
    return result;
}

inline std::optional<TraceParent> makeTraceParent(bool sampled
) noexcept
{
    std::array<unsigned char, 24> random{};
    if (RAND_bytes(random.data(), static_cast<int>(random.size())) !=
        1)
        return std::nullopt;
    std::array<char, 55> value{};
    value[0] = value[1] = '0';
    value[2] = value[35] = value[52] = '-';
    constexpr char digits[] = "0123456789abcdef";
    for (std::size_t index = 0; index < random.size(); ++index)
    {
        const auto offset = index < 16 ? 3 + index * 2
                                       : 36 + (index - 16) * 2;
        value[offset] = digits[random[index] >> 4];
        value[offset + 1] = digits[random[index] & 15];
    }
    value[53] = '0';
    value[54] = sampled ? '1' : '0';
    return parseTraceParent({value.data(), value.size()});
}
} // namespace arena::tracing
