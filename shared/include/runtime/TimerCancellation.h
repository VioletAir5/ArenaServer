/** @file
 * @brief Preserves error-code handling when cancelling an Asio timer.
 */
#pragma once

#include <boost/asio/steady_timer.hpp>
#include <boost/system/system_error.hpp>

namespace arena::runtime
{
/**
 * @brief Cancels pending waits and reports the result as an error code.
 * @param[in,out] timer The timer whose pending waits should complete.
 * @param[out] error The cancellation error, cleared on success.
 */
inline void cancelTimer(
    boost::asio::steady_timer& timer, boost::system::error_code& error
) noexcept
{
    try
    {
        timer.cancel();
        error.clear();
    }
    catch (const boost::system::system_error& failure)
    {
        error = failure.code();
    }
}
} // namespace arena::runtime
