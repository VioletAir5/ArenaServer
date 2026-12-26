// Private property oracle, never a performance/SLO workload.
#include "/home/wzt/ArenaServer/.cache/worktrees/day35-final-room-encoding/services/lobby/src/RoomMigration.cpp"
#include <iostream>
#include <random>
#include <array>

namespace service::lobby {
struct OracleState {
  RoomDirectoryLimits limits;
  std::uint64_t checks=0, randomChecks=0, overLimit=0;
  std::array<std::uint64_t,7> phases{};
  std::array<std::uint64_t,5> operationKinds{};
  std::array<std::uint64_t,3> lifecycles{};
  OracleState() { limits.maxOperationBytes=wireLimit; }
  void check(const RoomRouteRecord& room, const char* category) {
    if(!validRoom(room,limits))
      throw std::runtime_error(std::string("invalid oracle fixture: ")+category+" index="+std::to_string(checks));
    wire::DirectoryRoom proto;
    const auto bytes=encodeRoom(room,proto); // Fresh owning protobuf and string.
    const auto generated=proto.ByteSizeLong();
    const auto counted=roomWireSize(room);
    const auto expected=std::min(bytes.size(),wireLimit+1);
    if(generated!=bytes.size() || counted!=expected)
      throw std::runtime_error(std::string("SIZE_MISMATCH ")+category+" index="+std::to_string(checks)+
        " counted="+std::to_string(counted)+" expected="+std::to_string(expected)+
        " generated="+std::to_string(generated)+" serialized="+std::to_string(bytes.size()));
    ++checks; overLimit+=bytes.size()>wireLimit;
    ++phases[room.handoff ? 1+static_cast<unsigned>(room.handoff->phase) : 0];
    ++lifecycles[static_cast<unsigned>(room.lifecycle)];
    for(const auto& in:room.inbox) ++operationKinds[static_cast<unsigned>(in.operation.kind)];
  }
};
RoomRouteRecord plain() {
  RoomRouteRecord r;
  r.identity={1,1}; r.owner="source"; r.ownerEpoch=1;
  r.image={0,0,0,"x",0}; r.nextSequence=1;
  return r;
}
void applied(RoomRouteRecord& r, const std::string& id, std::uint64_t sequence,
             std::size_t response=0, std::int64_t expiry=0) {
  r.receipts.emplace(id,RoomReceipt{sequence,std::string(32,'f'),expiry,true,std::string(response,'r')});
}
void pending(RoomRouteRecord& r, RoomIngressKind kind, std::size_t payload, unsigned index) {
  RoomOperation op;
  op.id="pending/"+std::to_string(index); op.kind=kind;
  op.tick=kind==RoomIngressKind::Tick ? ++r.admittedTick : 0;
  op.payload=std::string(kind==RoomIngressKind::Tick ? payload : std::max<std::size_t>(1,payload),'p');
  const auto sequence=r.nextSequence++;
  r.receipts.emplace(op.id,RoomReceipt{sequence,operationFingerprint(op),0,false,{}});
  r.inbox.push_back({sequence,std::move(op)});
}
void handoff(RoomRouteRecord& r,unsigned phase,std::int64_t deadline=1,
             std::uint64_t sourceEpoch=1) {
  RoomHandoff h;
  h.id=16384; h.source="source"; h.target="target";
  h.sourceEpoch=sourceEpoch; h.targetEpoch=sourceEpoch+1; h.abortEpoch=sourceEpoch+2;
  h.cutoff=r.image.cursor; h.deadline=deadline;
  h.phase=static_cast<RoomMigrationPhase>(phase);
  if(h.phase==RoomMigrationPhase::Preparing) h.cutoff=0;
  if(h.phase==RoomMigrationPhase::Frozen || h.phase==RoomMigrationPhase::Transferred)
    h.frozenFingerprint=roomImageFingerprint(r.identity,r.image);
  if(h.phase==RoomMigrationPhase::Committed) h.frozenFingerprint=std::string(64,'a');
  r.owner=h.phase==RoomMigrationPhase::Committed ? h.target : h.source;
  r.ownerEpoch=h.phase==RoomMigrationPhase::Committed ? h.targetEpoch :
    h.phase==RoomMigrationPhase::Aborted ? h.abortEpoch : h.sourceEpoch;
  r.migrationWatermark=h.id; r.handoff=std::move(h);
}
std::size_t encodedSize(const RoomRouteRecord& r) { return encodeRoom(r).size(); }
void exactWireBoundary(OracleState& state,std::size_t target) {
  auto r=plain();r.image.cursor=1;r.nextSequence=2;applied(r,"a",1);
  std::size_t length=target-256;
  for(unsigned attempt=0;attempt<8;++attempt) {
    r.receipts.at("a").response.assign(length,'x');
    const auto got=encodedSize(r);
    if(got==target) {state.check(r,"exact-wire-boundary");return;}
    if(got<target) length+=target-got;
    else { if(got-target>length) break; length-=got-target; }
  }
  throw std::runtime_error("could not construct exact wire boundary "+std::to_string(target));
}
void nestedReceiptBoundary(OracleState& state,std::size_t target) {
  auto r=plain();r.image.cursor=1;r.nextSequence=2;applied(r,"a",1);
  // Find first legal nested message whose generated size is >= target,
  // then test that record and the immediate shorter response. This covers
  // exact lengths when reachable and both sides if varint growth skips one.
  std::size_t low=0,high=target;
  while(low<high) {
    const auto mid=low+(high-low)/2;r.receipts.at("a").response.assign(mid,'x');
    wire::DirectoryRoom proto;encodeRoom(r,proto);
    if(proto.receipts(0).ByteSizeLong()<target) low=mid+1; else high=mid;
  }
  r.receipts.at("a").response.assign(low,'x');state.check(r,"nested-receipt-at-or-above");
  if(low) {r.receipts.at("a").response.assign(low-1,'x');state.check(r,"nested-receipt-below");}
}
int runWireOracle() {
  OracleState state;
  constexpr std::uint64_t seed=0x4172456e613335ULL;
  std::mt19937_64 random(seed);
  const std::array<std::size_t,6> lengths{0,1,127,128,16383,16384};
  const std::array<std::int64_t,7> signedValues{0,1,63,64,8191,8192,INT64_MAX};
  const std::array<std::uint64_t,8> unsignedValues{0,1,127,128,16383,16384,UINT32_MAX,UINT64_MAX};
  for(unsigned n=0;n<1024;++n) {
    auto r=plain();r.identity={random()|1,random()|1};
    r.ownerEpoch=random()|1;r.image.tick=random();r.initialTick=r.image.tick ? random()%r.image.tick : 0;
    r.image.checksum=random();r.image.cursor=4+random()%32;
    r.image.logicalTick=random()%100000;r.admittedTick=r.image.logicalTick;
    r.image.checkpoint.assign(std::max<std::size_t>(1,lengths[random()%lengths.size()]),'i');
    r.nextSequence=r.image.cursor+1;
    const unsigned count=1+random()%4;
    for(unsigned j=0;j<count;++j)
      applied(r,"applied/"+std::to_string(j),j+1,lengths[random()%lengths.size()],signedValues[random()%signedValues.size()]);
    const unsigned pendingCount=random()%6;
    for(unsigned j=0;j<pendingCount;++j)
      pending(r,static_cast<RoomIngressKind>((n+j)%5),lengths[random()%lengths.size()],j);
    const unsigned phase=n%7;
    if(phase) handoff(r,phase-1,signedValues[1+random()%(signedValues.size()-1)]);
    if((!r.handoff || terminal(r.handoff->phase)) && r.inbox.empty())
      r.lifecycle=static_cast<RoomRouteLifecycle>(n%3);
    else if(r.handoff && terminal(r.handoff->phase)) r.lifecycle=RoomRouteLifecycle::Closing;
    state.check(r,"seeded-random-valid");++state.randomChecks;
  }
  for(const auto value:unsignedValues) {
    auto r=plain();r.image.tick=value;r.image.checksum=value;r.image.logicalTick=value;r.admittedTick=value;
    r.initialTick=value;r.identity={value ? value : 1,value ? value : 1};r.ownerEpoch=value ? value : 1;
    state.check(r,"unsigned-field-boundary");
    if(value) {r.image.cursor=value==UINT64_MAX ? UINT64_MAX-1 : value;r.nextSequence=r.image.cursor+1;
      applied(r,"a",r.image.cursor);state.check(r,"unsigned-cursor-sequence-boundary");
      for(unsigned phase=0;phase<6;++phase) {
        auto h=r;handoff(h,phase,1,std::min(value,UINT64_MAX-2));
        h.handoff->id=value;h.migrationWatermark=value;
        if(phase==5) h.handoff->frozenFingerprint=std::string(64,'b');
        state.check(h,"unsigned-handoff-boundary");
      }
    }
  }
  for(const auto value:signedValues) {
    auto r=plain();r.image.cursor=1;r.nextSequence=2;applied(r,"a",1,0,value);
    state.check(r,"zigzag-receipt-boundary");
    if(value) for(unsigned phase=0;phase<6;++phase) {
      auto h=r;handoff(h,phase,value,UINT64_MAX-2);
      state.check(h,"zigzag-handoff-boundary");
    }
  }
  for(const auto length:lengths) {
    auto r=plain();r.image.checkpoint.assign(std::max<std::size_t>(1,length),'i');
    r.image.cursor=1;r.nextSequence=2;applied(r,"a",1,length);
    state.check(r,"string-receipt-image-boundary");
    for(unsigned kind=0;kind<5;++kind) {
      auto op=plain();pending(op,static_cast<RoomIngressKind>(kind),length,0);
      state.check(op,"operation-kind-payload-boundary");
    }
    if(length && length<=128) {
      auto owner=plain();owner.owner.assign(length,'s');state.check(owner,"owner-label-boundary");
      auto receipt=plain();receipt.image.cursor=1;receipt.nextSequence=2;
      applied(receipt,std::string(length,'a'),1);state.check(receipt,"receipt-label-boundary");
      auto operation=plain();pending(operation,RoomIngressKind::Input,1,0);
      operation.receipts.clear();auto& op=operation.inbox[0].operation;
      op.id.assign(length,'p');operation.receipts.emplace(op.id,RoomReceipt{
        operation.inbox[0].sequence,operationFingerprint(op),0,false,{}});
      state.check(operation,"operation-label-boundary");
      for(unsigned phase=0;phase<6;++phase) {
        auto h=plain();handoff(h,phase);h.handoff->source.assign(length,'s');h.handoff->target.assign(length,'t');
        h.owner=phase==4 ? h.handoff->target : h.handoff->source;
        state.check(h,"handoff-label-boundary");
      }
    }
  }
  for(const auto target:std::array<std::size_t,4>{127,128,16383,16384}) nestedReceiptBoundary(state,target);
  exactWireBoundary(state,wireLimit-1);exactWireBoundary(state,wireLimit);exactWireBoundary(state,wireLimit+1);
  if(state.randomChecks!=1024 || !state.overLimit) throw std::runtime_error("missing random/oversize coverage");
  for(const auto n:state.phases) if(!n) throw std::runtime_error("missing optional/handoff phase coverage");
  for(const auto n:state.operationKinds) if(!n) throw std::runtime_error("missing operation kind coverage");
  for(const auto n:state.lifecycles) if(!n) throw std::runtime_error("missing lifecycle coverage");
  std::cout<<"WIRE_ORACLE_RESULT valid_random="<<state.randomChecks<<" checks="<<state.checks
           <<" oversize="<<state.overLimit<<" seed="<<seed<<" fixed_seed=1 diagnostic_only=1 full_flow=0 performance_slo=0\n";
  std::cout<<"WIRE_ORACLE_PHASES";for(const auto n:state.phases)std::cout<<' '<<n;std::cout<<'\n';
  std::cout<<"WIRE_ORACLE_KINDS";for(const auto n:state.operationKinds)std::cout<<' '<<n;std::cout<<'\n';
  std::cout<<"WIRE_ORACLE_LIFECYCLES";for(const auto n:state.lifecycles)std::cout<<' '<<n;std::cout<<'\n';
  return 0;
}
} // namespace service::lobby
int main() {
  try {return service::lobby::runWireOracle();}
  catch(const std::exception& error) {std::cerr<<"WIRE_ORACLE_FAILURE "<<error.what()<<'\n';return 1;}
}
