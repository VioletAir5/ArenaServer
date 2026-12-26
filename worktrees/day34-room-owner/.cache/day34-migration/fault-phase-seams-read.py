import subprocess
for pat in ['RoomMigrationPhase::Preparing','RoomMigrationPhase::Transferred','RoomMigrationPhase::Frozen','RoomMigrationPhase::Committed','driveMigration','migrationBudget']:
 r=subprocess.run(['rg','-n','-F',pat,'services/lobby/src/RoomCoordinator.cpp'],text=True,capture_output=True)
 print(pat);print(r.stdout)