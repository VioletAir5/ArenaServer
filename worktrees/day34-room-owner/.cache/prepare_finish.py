from pathlib import Path
p=Path('services/lobby/src/RoomCoordinator.cpp');s=p.read_text();s=s.replace('[self = shared_from_this(), admin](bool ok, Status status)','[self = shared_from_this(), admin](bool, Status status)');p.write_text(s)
p=Path('.cache/coordinator_tests.py');s=p.read_text().replace('lanes-green-2','prepare-green-full').replace('worker-green-3','worker-green-4');p.write_text(s)
p=Path('.cache/coordinator_build.py');s=p.read_text().replace('prepare-green-build','prepare-final-build');p.write_text(s)