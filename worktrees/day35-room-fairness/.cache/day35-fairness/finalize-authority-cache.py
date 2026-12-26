from pathlib import Path
import difflib,json,hashlib
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
out=root/'.cache/day35-fairness/authority-scheduler-proposal'
p=out/'LobbyAuthority-green.cpp';s=p.read_text()
old='''        catch (const std::bad_alloc&)
        {
            closeSlots(slots);
            failJobs(jobs, Error::Capacity);
            resume();
        }
        catch (...)
        {
            closeSlots(slots);
            failJobs(jobs, Error::InvalidState);
            resume();
        }
    }
    void pump()'''
new='''        catch (const std::bad_alloc&)
        {
            closeSlots(slots);
            failJobs(jobs, Error::Capacity);
            if (tick)
                if (auto current = published.load())
                    schedulingBlockedRevision = current->revision;
            resume();
        }
        catch (...)
        {
            closeSlots(slots);
            failJobs(jobs, Error::InvalidState);
            if (tick && jobs.empty())
                if (auto current = published.load())
                    schedulingBlockedRevision = current->revision;
            resume();
        }
    }
    void pump()'''
assert s.count(old)==1;s=s.replace(old,new);p.write_text(s)
p=out/'LobbyAuthority-green.h';s=p.read_text().replace(
'''        /// Unacknowledged due remains debt, including on shutdown.
''','''        /// Admitted counts ingress WAL ACK; applied counts canonical
        /// RoomApply WAL ACK. Unapplied due remains debt on shutdown.
''');p.write_text(s)
mapping={'LobbyAuthority.cpp':'services/lobby/src/LobbyAuthority.cpp','LobbyAuthority.h':'services/lobby/include/lobby/LobbyAuthority.h','LobbyAuthorityTest.cpp':'tests/lobby/LobbyAuthorityTest.cpp'}
pieces=[]
for name,path in mapping.items():
 green=name.replace('.cpp','-green.cpp').replace('.h','-green.h')
 pieces.extend(difflib.unified_diff((out/name).read_text().splitlines(True),(out/green).read_text().splitlines(True),fromfile='a/'+path,tofile='b/'+path))
(out/'implementation.patch').write_text(''.join(pieces))
manifest=json.loads((out/'manifest.json').read_text());manifest['candidate_sha256']={name:hashlib.sha256((out/name).read_bytes()).hexdigest() for name in ['LobbyAuthority-green.cpp','LobbyAuthority-green.h','LobbyAuthorityTest-red.cpp','LobbyAuthorityTest-green.cpp']}
(out/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
print(json.dumps(manifest['candidate_sha256']))
