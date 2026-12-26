from pathlib import Path
import shlex,json
root=Path.cwd();out=root/'.cache/orphan-stage-audit'
s=(root/'tests/lobby/RoomCoordinatorTest.cpp').read_text()
s=s.replace('    std::size_t executions{0}, hints{0};','    std::size_t executions{0}, hints{0};\n    std::map<int, std::size_t> hintStatuses;')
needle='                            arena::rpc::Response parsed;'
s=s.replace(needle,'''                            if (self->method == "room.freeze" || self->method == "room.retire")
                            {
                                arena::rpc::Response diagnostic;
                                diagnostic.ParseFromString(self->response);
                                ++self->owner.hintStatuses[static_cast<int>(diagnostic.status())];
                            }
'''+needle)
s=s.replace('    EXPECT_EQ(proxy.hints, rooms);','''    std::cout << "hint_statuses";
    for (const auto& [status, count] : proxy.hintStatuses) std::cout << " " << status << ":" << count;
    std::cout << "\\n";
    EXPECT_EQ(proxy.hints, rooms);''')
(out/'hint-diagnostic.cpp').write_text(s)
print('prepared cache-only diagnostic; no execution')