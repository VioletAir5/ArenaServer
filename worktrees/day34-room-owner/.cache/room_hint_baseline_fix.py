from pathlib import Path
p=Path('tests/lobby/RoomCoordinatorTest.cpp');s=p.read_text();a=s.rfind('TEST(');b=s.index('} // namespace',a);x=s[a:b]
x=x.replace('    Stack s(512);','    Stack s(512);\n    s.stopCoordinator();')
needle='''        s.transact(
            [&](auto& work, auto complete)
            {
                work.meta.set_incarnation_high_water(
                    1000 + std::min(rooms, start + 64) - 1
                );
                work.roomChanges = changes;
                Stack::capture(complete);
            }
        );'''
replacement='''        s.transact([&](auto& work,auto complete){
            work.meta.set_incarnation_high_water(1000+std::min(rooms,start+64)-1);
            for(auto index=start;index<rooms && index<start+64;++index)
            {
                auto* pending=work.meta.add_pending_rooms();
                pending->set_room_id(1000+index);pending->set_incarnation(1000+index);
                pending->set_created_unix_ms(1700000000000);
                pending->set_deadline_nanos(std::chrono::duration_cast<std::chrono::nanoseconds>((s.now()+10s).time_since_epoch()).count());
            }
            Stack::capture(complete);
        });
        s.transact([&](auto& work,auto complete){
            work.roomChanges=changes;work.meta.clear_pending_rooms();Stack::capture(complete);
        });'''
assert needle in x;x=x.replace(needle,replacement);needle='''    ASSERT_EQ(s.authority->snapshot()->directory->size(), rooms);''';assert needle in x;x=x.replace(needle,needle+'\n    s.openCoordinator();')
s=s[:a]+x+s[b:];p.write_text(s)
p=Path('.cache/room_hint_baseline.py');s=p.read_text().replace('baseline-build','baseline-build-2').replace('baseline-450','baseline-450-2');p.write_text(s)