#include <fcntl.h>
#include <link.h>
#include <pthread.h>
#include <sys/syscall.h>
#include <unistd.h>

#include <array>
#include <cerrno>
#include <cinttypes>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <ctime>

#ifndef ARENA_MUTEX_SAMPLE_MASK
#define ARENA_MUTEX_SAMPLE_MASK 31
#endif

extern "C" const ElfW(Ehdr) __ehdr_start;
extern "C" int __real_pthread_mutex_lock(pthread_mutex_t* mutex);

namespace
{
constexpr std::size_t siteSlots = 256;
constexpr std::uint64_t longThresholdNs = 50'000;
constexpr unsigned sampleMask = ARENA_MUTEX_SAMPLE_MASK;
static_assert((siteSlots & (siteSlots - 1)) == 0);
static_assert((sampleMask & (sampleMask + 1)) == 0);

std::uint64_t nanos(clockid_t clock)
{
    timespec now{};
    if (::clock_gettime(clock, &now) != 0)
        return 0;
    return static_cast<std::uint64_t>(now.tv_sec) * 1'000'000'000 +
           static_cast<std::uint64_t>(now.tv_nsec);
}

struct Site
{
    std::uintptr_t address{};
    std::uint64_t samples{};
    std::uint64_t elapsedNs{};
    std::uint64_t offCpuNs{};
    std::uint64_t longSamples{};
    std::uint64_t longOffCpuNs{};
    std::uint64_t maxOffCpuNs{};
};

struct Profile
{
    const char* const path;
    const std::uint64_t firstNs = nanos(CLOCK_MONOTONIC);
    const long tid = ::syscall(SYS_gettid);
    std::uint32_t chooser = static_cast<std::uint32_t>(tid) | 1U;
    std::array<Site, siteSlots> sites{};
    std::uint64_t attempts{};
    std::uint64_t sampled{};
    std::uint64_t lost{};

    bool takeSample() noexcept
    {
        ++attempts;
        chooser ^= chooser << 13;
        chooser ^= chooser >> 17;
        chooser ^= chooser << 5;
        const bool take = (chooser & sampleMask) == 0;
        sampled += take;
        return take;
    }

    void record(
        std::uintptr_t site,
        std::uint64_t elapsed,
        std::uint64_t offCpu
    ) noexcept
    {
        auto index = (site ^ (site >> 12) ^ (site >> 27)) %
                     sites.size();
        for (std::size_t probes = 0; probes < sites.size(); ++probes)
        {
            auto& value = sites[index];
            if (!value.address || value.address == site)
            {
                value.address = site;
                ++value.samples;
                value.elapsedNs += elapsed;
                value.offCpuNs += offCpu;
                if (offCpu >= longThresholdNs)
                {
                    ++value.longSamples;
                    value.longOffCpuNs += offCpu;
                }
                if (offCpu > value.maxOffCpuNs)
                    value.maxOffCpuNs = offCpu;
                return;
            }
            index = (index + 1) % sites.size();
        }
        ++lost;
    }

    ~Profile()
    {
        const auto lastNs = nanos(CLOCK_MONOTONIC);
        const int fd = ::open(
            path,
            O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC | O_NOFOLLOW,
            0600
        );
        if (fd < 0)
            return;
        char line[320];
        const auto emit = [&](int count)
        {
            if (count <= 0 ||
                static_cast<std::size_t>(count) >= sizeof(line))
                return false;
            ssize_t result;
            do
                result = ::write(
                    fd,
                    line,
                    static_cast<std::size_t>(count)
                );
            while (result < 0 && errno == EINTR);
            return result == count;
        };
        for (const auto& site : sites)
        {
            if (!site.samples)
                continue;
            if (!emit(std::snprintf(
                    line,
                    sizeof(line),
                    "site\t%ld\t%" PRIxPTR "\t%" PRIu64 "\t%" PRIu64
                    "\t%" PRIu64 "\t%" PRIu64 "\t%" PRIu64
                    "\t%" PRIu64 "\n",
                    tid,
                    site.address,
                    site.samples,
                    site.elapsedNs,
                    site.offCpuNs,
                    site.longSamples,
                    site.longOffCpuNs,
                    site.maxOffCpuNs
                )))
            {
                ::close(fd);
                return;
            }
        }
        emit(std::snprintf(
            line,
            sizeof(line),
            "thread\t%ld\t%" PRIu64 "\t%u\t%" PRIu64 "\t%" PRIu64
            "\t%" PRIu64 "\n",
            tid,
            lastNs > firstNs ? lastNs - firstNs : 0,
            sampleMask,
            attempts,
            sampled,
            lost
        ));
        ::close(fd);
    }
};
} // namespace

extern "C" __attribute__((noinline)) int
__wrap_pthread_mutex_lock(pthread_mutex_t* mutex)
{
    const int entryErrno = errno;
    static const char* const path = std::getenv(
        "ARENA_MUTEX_PROFILE_PATH"
    );
    if (!path || !*path)
    {
        errno = entryErrno;
        return __real_pthread_mutex_lock(mutex);
    }

    thread_local Profile profile{path};
    if (!profile.takeSample())
    {
        errno = entryErrno;
        return __real_pthread_mutex_lock(mutex);
    }

    const auto beforeWall = nanos(CLOCK_MONOTONIC);
    const auto beforeCpu = nanos(CLOCK_THREAD_CPUTIME_ID);
    errno = entryErrno;
    const int result = __real_pthread_mutex_lock(mutex);
    const int exitErrno = errno;
    const auto afterCpu = nanos(CLOCK_THREAD_CPUTIME_ID);
    const auto afterWall = nanos(CLOCK_MONOTONIC);
    if (!result && beforeWall && beforeCpu &&
        afterWall >= beforeWall && afterCpu >= beforeCpu)
    {
        const auto elapsed = afterWall - beforeWall;
        const auto cpu = afterCpu - beforeCpu;
        const auto returnPc = reinterpret_cast<std::uintptr_t>(
            __builtin_extract_return_addr(__builtin_return_address(0))
        );
        const auto imageBias = __ehdr_start.e_type == ET_DYN
                                   ? reinterpret_cast<std::uintptr_t>(
                                         &__ehdr_start
                                     )
                                   : 0;
        profile.record(
            returnPc - imageBias,
            elapsed,
            elapsed > cpu ? elapsed - cpu : 0
        );
    }
    else
    {
        ++profile.lost;
    }
    errno = exitErrno;
    return result;
}
