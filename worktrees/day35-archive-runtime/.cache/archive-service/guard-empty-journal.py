from pathlib import Path
import json,hashlib,subprocess,difflib
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-archive-runtime');cache=root/'.cache/archive-service';green=cache/'green';p=green/'services/lobby/src/LobbyService.cpp';s=p.read_text();old='''    if (!config.archive)
        return {};
    auto options = config.archive->store;''';new='''    if (!config.archive)
        return {};
    if (config.authority.journal.directory.empty())
        throw std::invalid_argument("archive requires a Lobby journal directory");
    auto options = config.archive->store;''';assert s.count(old)==1;p.write_text(s.replace(old,new,1));p.write_bytes(subprocess.run(['/usr/bin/clang-format-14','--style=file:/home/wzt/ArenaServer/.clang-format','--assume-filename='+str(root/p.relative_to(green))],input=p.read_bytes(),capture_output=True,check=True).stdout)
m=json.loads((cache/'manifest.json').read_text());patch=[]
for relative,item in m['files'].items():
 assert hashlib.sha256((root/relative).read_bytes()).hexdigest()==item['source_sha256'],relative
 item['green_sha256']=hashlib.sha256((green/relative).read_bytes()).hexdigest();patch.extend(difflib.unified_diff((root/relative).read_text().splitlines(True),(green/relative).read_text().splitlines(True),fromfile='a/'+relative,tofile='b/'+relative))
(cache/'manifest.json').write_text(json.dumps(m,indent=2)+'\n');(cache/'candidate.patch').write_text(''.join(patch));r=json.loads((cache/'review.json').read_text());r['invalid_configuration_side_effect_guard']='With archive enabled, empty authority.journal.directory throws synchronously before path derivation/directory creation; archive-disabled branch unchanged.';(cache/'review.json').write_text(json.dumps(r,indent=2)+'\n');print(json.dumps({'cache_only':True,'source_unchanged':True,'service_sha256':m['files']['services/lobby/src/LobbyService.cpp']['green_sha256'],'new_guard':'empty Lobby journal rejected before any archive directory effect'},indent=2))