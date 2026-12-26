#include "DueCohortCollector.candidate.h"
#include <cstdint>
extern "C" const std::uint64_t due_cohort_layout[] = {
sizeof(arena::benchmark::DueCohortCollector<2,2>),
sizeof(arena::benchmark::NormalDueCohort),
sizeof(service::lobby::AckLatencyHistogram),
arena::benchmark::NormalDueCohort::expected,
arena::benchmark::NormalDueCohort::bitmapWords,
arena::benchmark::NormalDueCohort::bitmapWords*sizeof(std::uint64_t),
sizeof(service::lobby::LobbyAuthority::AutoAckObservation)};
