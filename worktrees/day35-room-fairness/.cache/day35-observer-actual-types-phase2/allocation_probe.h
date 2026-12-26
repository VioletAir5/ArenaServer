/* Cache-only diagnostic ABI. Never link/preload into formal
 * performance ELFs. */
#ifndef ARENA_ALLOCATION_PROBE_H
#define ARENA_ALLOCATION_PROBE_H
#include <stddef.h>
#include <stdint.h>
#ifdef __cplusplus
extern "C"
{
#endif
    enum
    {
        ARENA_PROBE_TAGS = 16,
        ARENA_PROBE_APIS = 10,
        ARENA_PROBE_RECORDS = 65536
    };
    enum
    {
        ARENA_PROBE_REGISTRY_FULL = 1,
        ARENA_PROBE_REENTRY = 2,
        ARENA_PROBE_OVERFLOW = 4,
        ARENA_PROBE_BAD_TAG = 8,
        ARENA_PROBE_BAD_RECORD = 16
    };
    typedef struct
    {
        uint64_t requested_live, usable_live, provisional_chunk_live,
            count_live;
        uint64_t requested_peak, usable_peak, provisional_chunk_peak,
            count_peak;
        uint64_t allocations, frees, failures,
            calls[ARENA_PROBE_APIS];
        /* Conservative old+new overlap, since libc-internal moving
         * realloc cannot be sampled by interposition at its public
         * boundary. Not an exact peak. */
        uint64_t realloc_requested_overlap, realloc_usable_overlap;
    } ArenaProbeTotals;
    typedef struct
    {
        uint64_t version, flags, registry_bytes, registry_capacity;
        uint64_t enabled, total_ids;
        ArenaProbeTotals total, tags[ARENA_PROBE_TAGS];
    } ArenaProbeSnapshot;
    typedef struct
    {
        uintptr_t base;
        uint64_t id, requested, usable, alignment;
        uint32_t tag;
    } ArenaProbeAllocation;
    /* reset refuses enabled/live data; a reset must never erase
     * retained aliases. */
    int arena_probe_reset(void);
    void arena_probe_enable(int);
    uint32_t arena_probe_tag(uint32_t);
    void arena_probe_snapshot(ArenaProbeSnapshot*);
    int arena_probe_containing(const void*, ArenaProbeAllocation*);
    int arena_probe_id_live(uint64_t);
#ifdef __cplusplus
}
#endif
#endif
