add_executable(arena_atomic_journal_tests AtomicJournalTest.cpp)
target_link_libraries(arena_atomic_journal_tests PRIVATE arena_shared GTest::gtest_main)
if(ARENA_ENABLE_JOURNAL_LZ4)
    target_compile_definitions(arena_atomic_journal_tests PRIVATE ARENA_ENABLE_JOURNAL_LZ4=1)
endif()
target_compile_options(arena_atomic_journal_tests PRIVATE -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)
target_link_options(arena_atomic_journal_tests PRIVATE
    -Wl,--wrap=fdatasync -Wl,--wrap=renameat -Wl,--wrap=fsync -Wl,--wrap=_ZdlPv -Wl,--wrap=_ZdlPvm -Wl,--wrap=_Znwm
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined> -no-pie)
include(GoogleTest)
gtest_discover_tests(arena_atomic_journal_tests)
