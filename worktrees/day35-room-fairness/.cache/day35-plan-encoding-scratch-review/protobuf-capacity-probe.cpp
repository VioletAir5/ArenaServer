#include "lobby_state.pb.h"
#include <cstdint>
#include <iostream>
#include <string>
using Room = arena::lobby_state::DirectoryRoom;
constexpr std::size_t wireLimit = 4 * 1024 * 1024, guardLimit = 2 * wireLimit;
constexpr std::size_t heavy = 1536 * 1024;
void fill(Room& out, unsigned room, unsigned heavyIndex) {
  out.Clear(); out.set_version(2); out.set_room_id(room + 1); out.set_incarnation(1);
  out.set_owner("source"); out.set_owner_epoch(1); out.set_next_sequence(7);
  for (unsigned i=0;i<6;++i) {
    auto* row=out.add_receipts(); row->set_id("receipt/"+std::to_string(i));
    row->set_sequence(i+1); row->set_fingerprint(std::string(32,'f'));
    row->set_applied(true); row->set_expires_at(1000);
    row->set_response(i==heavyIndex ? std::string(heavy,'x') : std::string{});
  }
}
int main() {
  Room scratch;
  std::cout << "PROBE version=" << GOOGLE_PROTOBUF_VERSION << " default_report=" << scratch.SpaceUsedLong() << '\n';
  for(unsigned i=0;i<6;++i) {
    fill(scratch,i,i); const auto bytes=scratch.SerializeAsString();
    std::size_t capacity=0; for(const auto& row:scratch.receipts()) capacity+=row.response().capacity();
    const auto active=scratch.SpaceUsedLong(); if(bytes.size()>wireLimit) return 1;
    scratch.Clear(); const auto inactive=scratch.SpaceUsedLong();
    std::cout << "UNGUARDED index="<<i<<" wire="<<bytes.size()<<" active_report="<<active
              <<" response_cap_sum="<<capacity<<" cleared_count="<<scratch.receipts().ClearedCount()
              <<" inactive_report="<<inactive<<'\n';
    if(inactive<heavy*(i+1)) return 2;
  }
  if(scratch.SpaceUsedLong()<=guardLimit) return 3;
  { Room empty; empty.Swap(&scratch); }
  const auto reset=scratch.SpaceUsedLong(); if(reset>guardLimit) return 4;
  std::cout << "RESET report="<<reset<<" cleared_count="<<scratch.receipts().ClearedCount()<<'\n';
  unsigned resets=0;
  for(unsigned i=0;i<12;++i) {
    fill(scratch,i,i%6); const auto bytes=scratch.SerializeAsString(); if(bytes.size()>wireLimit) return 5;
    const auto before=scratch.SpaceUsedLong();
    if(before>guardLimit) { Room empty; empty.Swap(&scratch); ++resets; }
    const auto after=scratch.SpaceUsedLong(); if(after>guardLimit) return 6;
    std::cout << "GUARDED index="<<i<<" wire="<<bytes.size()<<" before_report="<<before<<" after_report="<<after<<'\n';
  }
  if(!resets) return 7;
  std::cout << "PROBE_COMPLETE resets="<<resets<<" diagnostic_only=1\n";
}
