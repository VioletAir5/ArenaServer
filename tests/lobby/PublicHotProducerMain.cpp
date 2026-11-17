/** @file
 * @brief Executes exactly one fixed, inherited public HOT producer
 * run.
 */
#include <charconv>
#include <cstdio>
#include <string_view>

#include "support/PublicHotProducer.h"

namespace
{
int descriptor(std::string_view value) noexcept
{
    if (value.empty() || value.size() > 10)
        return -1;
    for (const char c : value)
        if (c < '0' || c > '9')
            return -1;
    int result = -1;
    const auto parsed = std::from_chars(
        value.data(),
        value.data() + value.size(),
        result
    );
    return parsed.ec == std::errc{} &&
                   parsed.ptr == value.data() + value.size() &&
                   result >= 3
               ? result
               : -1;
}
} // namespace
int main(int argc, char** argv)
{
    if (argc != 5 || std::string_view(argv[1]) != "--socket-fd" ||
        std::string_view(argv[3]) != "--control-fd")
    {
        std::fputs(
            "usage: arena_public_hot_producer --socket-fd N "
            "--control-fd N\n",
            stderr
        );
        return 64;
    }
    const int tcp = descriptor(argv[2]),
              control = descriptor(argv[4]);
    if (tcp < 0 || control < 0 || tcp == control)
    {
        std::fputs("invalid inherited descriptors\n", stderr);
        return 64;
    }
    const auto result = service::test::public_hot::runProducer(
        tcp,
        control
    );
    std::fprintf(
        stderr,
        "public transport failure=%u generated=%llu written=%llu "
        "replied=%llu outstanding=%llu; AH acceptance is separate\n",
        static_cast<unsigned>(result.failure),
        static_cast<unsigned long long>(result.generated),
        static_cast<unsigned long long>(result.written),
        static_cast<unsigned long long>(result.replies),
        static_cast<unsigned long long>(result.unresolvedAtClose)
    );
    return result.failure == service::test::public_hot::
                                 ProducerFailure::None &&
                   (result.flags & 16)
               ? 0
               : 1;
}
