import pathlib,subprocess,hashlib,json
root=pathlib.Path(__file__).resolve().parents[2]
proto=root/'services/lobby/proto/lobby_state.proto'
current=proto.read_text();marker='// Independent version-one archive metadata;'
assert marker in current
original=subprocess.check_output(['git','show','HEAD:services/lobby/proto/lobby_state.proto'],cwd=root,text=True)
proto.write_text(original.rstrip()+'\n\n'+current[current.index(marker):].rstrip()+'\n')
owned=['services/lobby/include/lobby/RoomDirectory.h','services/lobby/include/lobby/RoomMigration.h','services/lobby/src/RoomDirectory.cpp','services/lobby/src/RoomMigration.cpp','services/lobby/proto/lobby_state.proto','tests/lobby/RoomArchiveMigrationTest.cpp','services/lobby/CMakeLists.txt','tests/lobby/CMakeLists.txt']
def sha(p):return hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest()
store={'services/lobby/include/lobby/ReplayArchiveStore.h':'fcbe4f9ada97946714a63eaf843d18ae04f581565e9633a41a648fbec9a7fc9b','services/lobby/src/ReplayArchiveStore.cpp':'e68af823fb2f0f3f7a2b88f8d41921d978820a217f1778de4f6aba4f6c2a66be','tests/lobby/ReplayArchiveStoreTest.cpp':'00339ff5b6294d7e8421c08d09b60bcfbd405901cd4e284a550a6dccfdd5e726'}
assert all(sha(root/p)==v for p,v in store.items())
out=root/'.cache/archive-manifest/prepared';out.mkdir(exist_ok=True)
for p in owned:
 f=out/p;f.parent.mkdir(parents=True,exist_ok=True);f.write_bytes((root/p).read_bytes())
manifest={'stage':'source-only preparation; no configure/build/test performed for manifest slice','base':subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip(),'owned_sha':{p:sha(root/p) for p in owned},'candidate_cpp':str(root/'.cache/archive-manifest/RoomMigration.candidate.cpp'),'candidate_sha':sha(root/'.cache/archive-manifest/RoomMigration.candidate.cpp'),'store_frozen_sha':store,'test_cases':13,'red_entry':'RoomArchiveMigrationTest.RealWalAckPublishesHeadAndDeletesOnlyStrictlyOlderExactKeys','notes':['product planner deliberately rejects RoomArchivePublish with NotDurable until real RED is recorded','candidate cached only; old v2 fields and legacy v1 untouched','previously canonical base+current writes-first exact source equality; end strictly before base/current physical image','no Authority/Coordinator/default archive enablement/controller/export changes','future Authority synthetic cutoff classifier must exclude pure archive changes','archive files/previous links still need validated archive view before startup/export can succeed']}
(out/'manifest.json').write_text(json.dumps(manifest,indent=2))
print(json.dumps(manifest,indent=2))