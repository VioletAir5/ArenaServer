/** @file
 * @brief Sends typed diagnostic records over a bounded Unix datagram.
 */
#pragma once

#include <string_view>

#include "logging/StructuredLog.h"

namespace arena::logging
{
/** @brief Creates an explicitly configured nonblocking log transport.
 * @param[in] path Absolute filesystem socket path, at most 107 bytes
 * and without embedded NUL bytes. Abstract sockets are not accepted.
 * @return Copyable writer that strongly owns one close-on-exec
 * socket.
 * @throws std::invalid_argument Invalid path, without including it.
 * @throws std::runtime_error Socket creation failed, without input
 * text.
 *
 * Supply only complete newline-terminated records from encode(). Each
 * call sends the original bytes as one datagram, without an envelope,
 * allocation, retry or partial-record continuation. EAGAIN,
 * EWOULDBLOCK and EINTR return WouldBlock with zero consumed bytes.
 * Other failures return Failed with zero consumed bytes. Progress
 * means local kernel acceptance, never collector receipt or
 * durability.
 *
 * The collector need not exist at construction. No thread, timer,
 * queue, filesystem entry or collector connection is created. Copies
 * retain the descriptor; its last owner closes it without draining.
 * Calls may run concurrently, but destruction must not race use of
 * the same writer object. StructuredLog still requires explicit
 * bounded drain.
 */
StructuredLog::Write unixDatagramWriter(std::string_view path);
} // namespace arena::logging
