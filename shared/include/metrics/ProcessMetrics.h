/** @file
 * @brief Creates the optional process-owned metrics registry.
 */
#pragma once

#include <cstdlib>
#include <memory>
#include <string_view>

#include "metrics/Registry.h"

namespace arena::metrics
{
/** @brief Enables metrics explicitly with ARENA_METRICS=1. */
inline std::shared_ptr<Registry> processMetrics(Service service)
{
    const auto* enabled = std::getenv("ARENA_METRICS");
    if (!enabled || std::string_view(enabled) != "1")
        return {};
    return std::make_shared<Registry>(service);
}
} // namespace arena::metrics
