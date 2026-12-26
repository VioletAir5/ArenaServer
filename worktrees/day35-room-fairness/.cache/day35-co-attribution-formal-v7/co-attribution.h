#pragma once
#include <array>
#include <atomic>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <source_location>
namespace day35co {
inline std::atomic<std::uint64_t> nextInstance{0};
inline std::uint64_t mono() noexcept {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(
        std::chrono::steady_clock::now().time_since_epoch()).count();
}
// Context causes: direct0, action callback1, semantic(false,OK)2,
// RPC completion3, RPC synchronous admission4. Unknown status63.
struct Context { unsigned cause{0}, status{63}, kind{0}, origin{0}; };
struct Row { std::uint64_t key{0}, count{0}; };
struct Slot {
    std::uint64_t token{0};
    unsigned actionOrigin{0}, rpcOrigin{0}, actionKind{0}, lane{2};
    bool action{false}, rpc{false}, ambiguous{false};
};
struct Diagnostics {
    static constexpr unsigned slotsN=8192, rowsN=2048;
    std::array<Slot,slotsN> slots{};
    std::array<Row,rowsN> rejected{}, events{};
    Context current{};
    const std::uint64_t instance=nextInstance.fetch_add(1,std::memory_order_relaxed)+1;
    const std::uint64_t born=mono();
    std::uint64_t rejectedTotal{0}, released{0}, successes{0}, releaseMiss{0},
        rejectOverflow{0}, eventOverflow{0}, contextCollision{0}, contextMissing{0}, unscoped{0}, badKey{0};
    static std::uint64_t key(unsigned line,unsigned lane,Context c) noexcept {
        return 1+std::uint64_t(line)+(std::uint64_t(lane)<<16)+
            (std::uint64_t(c.cause)<<18)+(std::uint64_t(c.status)<<22)+
            (std::uint64_t(c.kind)<<28)+(std::uint64_t(c.origin)<<32);
    }
    void add(std::array<Row,rowsN>& rows,std::uint64_t k,std::uint64_t& overflow) noexcept {
        auto at=(k*11400714819323198485ull)>>(64-11);
        for(unsigned i=0;i<rowsN;++i) {
            auto& r=rows[(at+i)%rowsN];
            if(!r.key||r.key==k){r.key=k;++r.count;return;}
        }
        ++overflow;
    }
    unsigned bounded(unsigned value,unsigned max,unsigned fallback) noexcept {
        if(value<=max)return value;
        ++badKey;return fallback;
    }
    Context safe(Context c) noexcept {
        c.cause=bounded(c.cause,15,0);c.status=bounded(c.status,63,63);
        c.kind=bounded(c.kind,15,0);c.origin=bounded(c.origin,65535,0);return c;
    }
    Slot* slot(std::uint64_t token,bool create) noexcept {
        if(!token){++unscoped;return nullptr;}
        auto& s=slots[token%slotsN];
        if(s.token==token)return &s;
        if(s.token){++contextCollision;return nullptr;}
        if(!create){++contextMissing;return nullptr;}
        s.token=token;return &s;
    }
    void event(unsigned type,unsigned line,unsigned lane,unsigned status,unsigned kind=0) noexcept {
        Context c{type,bounded(status,63,63),kind,0};
        add(events,key(bounded(line,65535,0),bounded(lane,2,2),safe(c)),eventOverflow);
    }
    void actionStart(std::uint64_t token,unsigned line,unsigned kind,unsigned lane) noexcept {
        if(auto* s=slot(token,true)){
            if(s->action){s->ambiguous=true;++contextCollision;}
            s->action=true;s->actionOrigin=line;s->actionKind=kind;s->lane=lane;
        }
    }
    Context actionResult(std::uint64_t token,bool ok,unsigned status) noexcept {
        Context c{!ok&&status==0?2u:1u,status,0,0};
        if(auto* s=slot(token,false)){
            if(s->action&&!s->ambiguous){c.origin=s->actionOrigin;c.kind=s->actionKind;}
            else ++contextMissing;
            s->action=false;
            event(6,c.origin,s->lane,status,ok?1:0);
        } else {
            event(6,0,2,status,ok?1:0);
        }
        return safe(c);
    }
    void rpcStart(std::uint64_t token,unsigned line,unsigned lane) noexcept {
        if(auto* s=slot(token,true)){
            if(s->rpc){s->ambiguous=true;++contextCollision;}
            s->rpc=true;s->rpcOrigin=line;s->lane=lane;
        }
    }
    void rpcAdmission(std::uint64_t token,unsigned line,unsigned lane,bool ok,unsigned status) noexcept {
        event(7,line,lane,status,ok?1:0);
        if(!ok)if(auto* s=slot(token,false))s->rpc=false;
    }
    Context rpcResult(std::uint64_t token,unsigned status) noexcept {
        Context c{3,status,0,0};
        if(auto* s=slot(token,false)){
            if(s->rpc&&!s->ambiguous)c.origin=s->rpcOrigin;else ++contextMissing;
            event(8,c.origin,s->lane,status);s->rpc=false;
        } else {
            event(8,0,2,status);
        }
        return safe(c);
    }
    void reject(unsigned line,unsigned lane) noexcept {
        ++rejectedTotal;
        add(rejected,key(bounded(line,65535,0),bounded(lane,2,2),safe(current)),rejectOverflow);
    }
    void finished(std::uint64_t token,bool success) noexcept {
        ++released;if(success)++successes;
        auto& s=slots[token%slotsN];if(s.token==token)s=Slot{};
    }
    void authority(bool admission,bool roomOnly,bool ok,unsigned code) noexcept {
        // AH raw error code:0=success, otherwise enum(Error)+1.
        event(admission?9:10,0,2,code,(roomOnly?2u:0u)+(ok?1u:0u));
    }
    void dump(std::uint64_t statsRejected,bool stopped,std::size_t stateBytes,
              std::size_t actionBytes,const void* state,const void* authority) const noexcept {
        std::uint64_t sum=0;
        for(const auto& r:rejected)sum+=r.count;
        std::fprintf(stderr,"D35_CO_HEADER schema=1 instance=%llu born_ns=%llu end_ns=%llu state=%llu authority=%llu stopped=%u stats_rejected=%llu diag_rejected=%llu row_sum=%llu reject_overflow=%llu event_overflow=%llu context_collision=%llu context_missing=%llu unscoped_lookups=%llu bad_key=%llu released=%llu successes=%llu release_miss=%llu diag_bytes=%zu state_bytes=%zu action_bytes=%zu source=%s commit=%s\n",
            (unsigned long long)instance,(unsigned long long)born,(unsigned long long)mono(),
            (unsigned long long)(std::uintptr_t)state,(unsigned long long)(std::uintptr_t)authority,
            (unsigned)stopped,(unsigned long long)statsRejected,(unsigned long long)rejectedTotal,
            (unsigned long long)sum,(unsigned long long)rejectOverflow,(unsigned long long)eventOverflow,
            (unsigned long long)contextCollision,(unsigned long long)contextMissing,(unsigned long long)unscoped,(unsigned long long)badKey,
            (unsigned long long)released,(unsigned long long)successes,(unsigned long long)releaseMiss,
            sizeof(*this),stateBytes,actionBytes,DAY35_CO_SOURCE_SHA,DAY35_CO_SOURCE_COMMIT);
        auto print=[&](const char* marker,const auto& rows){for(const auto& r:rows)if(r.key){
            auto k=r.key-1;
            std::fprintf(stderr,"%s instance=%llu line=%u lane=%u cause=%u status=%u kind=%u origin=%u count=%llu\n",marker,
                (unsigned long long)instance,unsigned(k&65535),unsigned((k>>16)&3),
                unsigned((k>>18)&15),unsigned((k>>22)&63),unsigned((k>>28)&15),
                unsigned((k>>32)&65535),(unsigned long long)r.count);
        }};
        print("D35_CO_REJECT",rejected);print("D35_CO_EVENT",events);
        std::fprintf(stderr,"D35_CO_FOOTER instance=%llu conservation=%u\n",(unsigned long long)instance,
            unsigned(statsRejected==rejectedTotal&&sum+rejectOverflow==rejectedTotal));
    }
};
static_assert(sizeof(Diagnostics)<512*1024);
struct Scope {
    Diagnostics& d;Context old;
    Scope(Diagnostics& value,Context c) noexcept:d(value),old(value.current){d.current=c;}
    ~Scope(){d.current=old;}
};
} // namespace day35co
