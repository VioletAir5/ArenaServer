/* Unscored, cache-only GNU-libc allocation interposer. No dlsym, IO
 * or heap bookkeeping. Root must validate the exact glibc ABI before
 * loading it. */
#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif
#include "allocation_probe.h"

#include <malloc.h>
#include <string.h>
#include <unistd.h>

#include <errno.h>
#include <stdatomic.h>
#include <stdint.h>
#if !defined(__GLIBC__) || !defined(__x86_64__)
#error                                                               \
    "This diagnostic is bound to GNU libc x86-64, not a portable allocator"
#endif
_Static_assert(
    sizeof(size_t) == 8,
    "Bind target pointer/chunk assumptions explicitly"
);
_Static_assert(
    ATOMIC_LONG_LOCK_FREE == 2 && ATOMIC_INT_LOCK_FREE == 2,
    "Diagnostic atomics must not call a hidden allocating runtime"
);
extern void* __libc_malloc(size_t);
extern void* __libc_calloc(size_t, size_t);
extern void* __libc_realloc(void*, size_t);
extern void __libc_free(void*);
extern void* __libc_memalign(size_t, size_t);

typedef struct
{
    uintptr_t pointer;
    uint64_t id, requested, usable, alignment;
    uint32_t tag;
} Record;
static Record records[ARENA_PROBE_RECORDS];
static ArenaProbeTotals total, tags[ARENA_PROBE_TAGS];
static atomic_flag lock = ATOMIC_FLAG_INIT;
static _Atomic uint64_t flags;
static uint64_t enabled, serial;
static __thread unsigned depth
    __attribute__((tls_model("initial-exec")));
static __thread uint32_t current_tag
    __attribute__((tls_model("initial-exec")));
static void invalid(uint64_t flag)
{
    atomic_fetch_or_explicit(&flags, flag, memory_order_relaxed);
}
static void acquire(void)
{
    while (
        atomic_flag_test_and_set_explicit(&lock, memory_order_acquire)
    )
    {
    };
}
static void release(void)
{
    atomic_flag_clear_explicit(&lock, memory_order_release);
}
static void add(uint64_t* value, uint64_t amount)
{
    if (UINT64_MAX - *value < amount)
    {
        invalid(ARENA_PROBE_OVERFLOW);
        *value = UINT64_MAX;
    }
    else
        *value += amount;
}
static void subtract(uint64_t* value, uint64_t amount)
{
    if (*value < amount)
    {
        invalid(ARENA_PROBE_BAD_RECORD);
        *value = 0;
    }
    else
        *value -= amount;
}
static uint64_t maximum(uint64_t a, uint64_t b)
{
    return a > b ? a : b;
}
static size_t find(uintptr_t pointer, int insert)
{
    size_t hole = ARENA_PROBE_RECORDS;
    size_t p = ((pointer >> 4) * UINT64_C(11400714819323198485)) &
               (ARENA_PROBE_RECORDS - 1);
    for (size_t n = 0; n < ARENA_PROBE_RECORDS;
         ++n, p = (p + 1) & (ARENA_PROBE_RECORDS - 1))
    {
        if (records[p].pointer == pointer)
            return p;
        if (records[p].pointer == 1 && hole == ARENA_PROBE_RECORDS)
            hole = p;
        if (!records[p].pointer)
            return insert ? (hole == ARENA_PROBE_RECORDS ? p : hole)
                          : ARENA_PROBE_RECORDS;
    }
    return insert ? hole : ARENA_PROBE_RECORDS;
}
static uint64_t chunk(const Record* r)
{
    /* CONDITIONAL allowance, NOT verified actual chunk ownership. GNU
     * libc header/alignment mapping-prefix assumptions need a
     * separate source audit; usable+this allowance alone cannot
     * certify the2MiB requirement or RSS. */
    if (r->alignment > UINT64_MAX - 2 * sizeof(size_t) ||
        UINT64_MAX - r->usable < 2 * sizeof(size_t) + r->alignment)
    {
        invalid(ARENA_PROBE_OVERFLOW);
        return UINT64_MAX;
    }
    return r->usable + 2 * sizeof(size_t) + r->alignment;
}
static void charge(ArenaProbeTotals* t, const Record* r)
{
    add(&t->requested_live, r->requested);
    add(&t->usable_live, r->usable);
    add(&t->provisional_chunk_live, chunk(r));
    add(&t->count_live, 1);
    add(&t->allocations, 1);
    t->requested_peak = maximum(t->requested_peak, t->requested_live);
    t->usable_peak = maximum(t->usable_peak, t->usable_live);
    t->provisional_chunk_peak = maximum(
        t->provisional_chunk_peak,
        t->provisional_chunk_live
    );
    t->count_peak = maximum(t->count_peak, t->count_live);
}
static void uncharge(ArenaProbeTotals* t, const Record* r)
{
    subtract(&t->requested_live, r->requested);
    subtract(&t->usable_live, r->usable);
    subtract(&t->provisional_chunk_live, chunk(r));
    subtract(&t->count_live, 1);
    add(&t->frees, 1);
}
static void record(
    void* pointer, size_t requested, size_t alignment, uint32_t tag
)
{
    if (!pointer)
        return;
    const size_t p = find((uintptr_t)pointer, 1);
    if (p == ARENA_PROBE_RECORDS)
    {
        invalid(ARENA_PROBE_REGISTRY_FULL);
        return;
    }
    if (records[p].pointer > 1)
    {
        invalid(ARENA_PROBE_BAD_RECORD);
        return;
    }
    if (serial == UINT64_MAX)
    {
        invalid(ARENA_PROBE_OVERFLOW);
        return;
    }
    Record r = {
        (uintptr_t)pointer,
        ++serial,
        requested,
        malloc_usable_size(pointer),
        alignment,
        tag};
    if (r.usable < requested || tag >= ARENA_PROBE_TAGS)
    {
        invalid(ARENA_PROBE_BAD_RECORD);
        return;
    }
    records[p] = r;
    charge(&total, &r);
    charge(&tags[tag], &r);
}
static void remove_record(size_t p)
{
    if (p == ARENA_PROBE_RECORDS)
        return;
    uncharge(&total, &records[p]);
    uncharge(&tags[records[p].tag], &records[p]);
    records[p].pointer = 1;
}
static void call(unsigned api)
{
    if (enabled)
    {
        add(&total.calls[api], 1);
        add(&tags[current_tag].calls[api], 1);
    }
}
static void failed(void)
{
    if (enabled)
    {
        add(&total.failures, 1);
        add(&tags[current_tag].failures, 1);
    }
}
static int enter(void)
{
    if (depth++)
    {
        invalid(ARENA_PROBE_REENTRY);
        --depth;
        return 0;
    }
    acquire();
    return 1;
}
static void leave(void)
{
    release();
    --depth;
}
void* malloc(size_t size)
{
    if (!enter())
        return __libc_malloc(size);
    call(0);
    void* p = __libc_malloc(size);
    if (p && enabled)
        record(p, size, 16, current_tag);
    else if (!p)
        failed();
    leave();
    return p;
}
void* calloc(size_t count, size_t size)
{
    if (!enter())
        return __libc_calloc(count, size);
    call(1);
    void* p = __libc_calloc(count, size);
    if (p && enabled)
    {
        if (count && size > SIZE_MAX / count)
            invalid(ARENA_PROBE_OVERFLOW);
        else
            record(p, count * size, 16, current_tag);
    }
    else if (!p)
        failed();
    leave();
    return p;
}
void free(void* pointer)
{
    if (!enter())
    {
        __libc_free(pointer);
        return;
    }
    call(2);
    const size_t p = pointer ? find((uintptr_t)pointer, 0)
                             : ARENA_PROBE_RECORDS;
    /* Keep charge and lock through the real physical deallocation. */
    __libc_free(pointer);
    remove_record(p);
    leave();
}
static void* resize(void* pointer, size_t size, unsigned api)
{
    if (!enter())
        return __libc_realloc(pointer, size);
    call(api);
    const size_t old = pointer ? find((uintptr_t)pointer, 0)
                               : ARENA_PROBE_RECORDS;
    const uint32_t tag = old == ARENA_PROBE_RECORDS
                             ? current_tag
                             : records[old].tag;
    const size_t alignment = old == ARENA_PROBE_RECORDS
                                 ? 16
                                 : records[old].alignment;
    void* p = __libc_realloc(pointer, size);
    if (p && old != ARENA_PROBE_RECORDS)
    {
        const uint64_t usable = malloc_usable_size(p);
        uint64_t requested_overlap = total.requested_live,
                 usable_overlap = total.usable_live;
        add(&requested_overlap, size);
        add(&usable_overlap, usable);
        total.realloc_requested_overlap = maximum(
            total.realloc_requested_overlap,
            requested_overlap
        );
        total.realloc_usable_overlap = maximum(
            total.realloc_usable_overlap,
            usable_overlap
        );
        requested_overlap = tags[tag].requested_live;
        usable_overlap = tags[tag].usable_live;
        add(&requested_overlap, size);
        add(&usable_overlap, usable);
        tags[tag].realloc_requested_overlap = maximum(
            tags[tag].realloc_requested_overlap,
            requested_overlap
        );
        tags[tag].realloc_usable_overlap = maximum(
            tags[tag].realloc_usable_overlap,
            usable_overlap
        );
    }
    if (p || (!size && pointer))
    {
        const int tracked = old != ARENA_PROBE_RECORDS;
        remove_record(old);
        if (p && (enabled || tracked))
            record(p, size, alignment, tag);
    }
    else if (!p)
        failed();
    leave();
    return p;
}
void* realloc(void* pointer, size_t size)
{
    return resize(pointer, size, 3);
}
void* reallocarray(void* pointer, size_t count, size_t size)
{
    if (count && size > SIZE_MAX / count)
    {
        if (enter())
        {
            call(4);
            failed();
            leave();
        }
        errno = ENOMEM;
        return NULL;
    }
    return resize(pointer, count * size, 4);
}
static void* aligned(size_t alignment, size_t size, unsigned api)
{
    if (!enter())
        return __libc_memalign(alignment, size);
    call(api);
    void* p = __libc_memalign(alignment, size);
    if (p && enabled)
        record(p, size, maximum(alignment, 16), current_tag);
    else if (!p)
        failed();
    leave();
    return p;
}
void* memalign(size_t alignment, size_t size)
{
    return aligned(alignment, size, 5);
}
void* aligned_alloc(size_t alignment, size_t size)
{
    return aligned(alignment, size, 6);
}
int posix_memalign(void** result, size_t alignment, size_t size)
{
    if (alignment < sizeof(void*) || (alignment & (alignment - 1)))
        return EINVAL;
    const int saved = errno;
    void* p = aligned(alignment, size, 7);
    const int error = p ? 0 : ENOMEM;
    errno = saved;
    if (p)
        *result = p;
    return error;
}
void* valloc(size_t size)
{
    return aligned((size_t)getpagesize(), size, 8);
}
void* pvalloc(size_t size)
{
    const size_t page = (size_t)getpagesize();
    if (size > SIZE_MAX - (page - 1))
    {
        if (enter())
        {
            call(9);
            failed();
            leave();
        }
        errno = ENOMEM;
        return NULL;
    }
    return aligned(
        page,
        size ? ((size + page - 1) / page) * page : page,
        9
    );
}
int arena_probe_reset(void)
{
    if (!enter())
        return 0;
    if (enabled || total.count_live)
    {
        leave();
        return 0;
    }
    memset(records, 0, sizeof(records));
    memset(&total, 0, sizeof(total));
    memset(tags, 0, sizeof(tags));
    serial = 0;
    atomic_store(&flags, 0);
    leave();
    return 1;
}
void arena_probe_enable(int value)
{
    if (!enter())
        return;
    enabled = value != 0;
    leave();
}
uint32_t arena_probe_tag(uint32_t value)
{
    const uint32_t old = current_tag;
    if (value >= ARENA_PROBE_TAGS)
    {
        invalid(ARENA_PROBE_BAD_TAG);
        return old;
    }
    current_tag = value;
    return old;
}
void arena_probe_snapshot(ArenaProbeSnapshot* out)
{
    if (!out)
    {
        invalid(ARENA_PROBE_BAD_RECORD);
        return;
    }
    if (!enter())
    {
        out->version = 1;
        out->flags = ARENA_PROBE_REENTRY;
        return;
    }
    out->version = 1;
    out->flags = atomic_load(&flags);
    out->registry_bytes = sizeof(records) + sizeof(total) +
                          sizeof(tags);
    out->registry_capacity = ARENA_PROBE_RECORDS;
    out->enabled = enabled;
    out->total_ids = serial;
    out->total = total;
    memcpy(out->tags, tags, sizeof(tags));
    leave();
}
int arena_probe_containing(
    const void* value, ArenaProbeAllocation* out
)
{
    if (!out)
    {
        invalid(ARENA_PROBE_BAD_RECORD);
        return 0;
    }
    const uintptr_t address = (uintptr_t)value;
    int found = 0;
    if (!enter())
        return 0;
    for (size_t i = 0; i < ARENA_PROBE_RECORDS; ++i)
        if (records[i].pointer > 1 && address >= records[i].pointer &&
            address - records[i].pointer < records[i].usable)
        {
            Record r = records[i];
            out->base = r.pointer;
            out->id = r.id;
            out->requested = r.requested;
            out->usable = r.usable;
            out->alignment = r.alignment;
            out->tag = r.tag;
            found = 1;
            break;
        }
    leave();
    return found;
}
int arena_probe_id_live(uint64_t id)
{
    int live = 0;
    if (!enter())
        return 0;
    for (size_t i = 0; i < ARENA_PROBE_RECORDS; ++i)
        if (records[i].pointer > 1 && records[i].id == id)
        {
            live = 1;
            break;
        }
    leave();
    return live;
}
