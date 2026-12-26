#define _GNU_SOURCE
#include <time.h>
#include <sys/syscall.h>
#include <unistd.h>
#include <stdatomic.h>
static _Atomic long long begun;
int clock_gettime(clockid_t id, struct timespec *value) {
    int result = (int)syscall(SYS_clock_gettime, id, value);
    if (result != 0 || id != CLOCK_REALTIME) return result;
    struct timespec monotonic;
    if (syscall(SYS_clock_gettime, CLOCK_MONOTONIC, &monotonic) != 0) return result;
    long long now = monotonic.tv_sec * 1000000000LL + monotonic.tv_nsec;
    long long zero = 0;
    atomic_compare_exchange_strong(&begun, &zero, now);
    if (now - atomic_load(&begun) >= 150000000LL) value->tv_sec -= 6;
    return result;
}