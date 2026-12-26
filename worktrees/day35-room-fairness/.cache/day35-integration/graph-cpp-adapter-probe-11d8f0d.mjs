import fs from "node:fs";
import path from "node:path";
import {pathToFileURL} from "node:url";
import crypto from "node:crypto";
const pluginRoot="C:/Users/wuzhitao/Documents/Codex/tools/Understand-Anything-codex/understand-anything-plugin";
const core=await import(pathToFileURL(path.join(pluginRoot,"packages/core/dist/index.js")).href);
const {TreeSitterPlugin,builtinLanguageConfigs}=core;
const repo="\\\\wsl.localhost\\Ubuntu\\home\\wzt\\ArenaServer";
const root=repo+"\\.cache\\worktrees\\day35-room-fairness";
const dest=root+"\\.cache\\day35-integration\\graph-cpp-adapter-probe-11d8f0d.json";
const sha=b=>crypto.createHash("sha256").update(b).digest("hex");
const baselineFiles=["knowledge-graph.json","meta.json","config.json"].map(n=>repo+"\\.ua\\"+n);
const before=Object.fromEntries(baselineFiles.filter(p=>fs.existsSync(p)).map(p=>[p,sha(fs.readFileSync(p))]));
const c=builtinLanguageConfigs.find(v=>v.id==="c");
const cpp=builtinLanguageConfigs.find(v=>v.id==="cpp");
if(!c||!cpp)throw Error("official configs unavailable");
const defaults=new TreeSitterPlugin(builtinLanguageConfigs.filter(v=>["c","cpp"].includes(v.id)));
const cppWithHeader={...cpp,extensions:[...new Set([...cpp.extensions,".h"])]};
const forced=new TreeSitterPlugin([cppWithHeader]);
await defaults.init();await forced.init();
const files=["services/lobby/src/RoomJobIndex.h","services/lobby/src/RoomCoordinator.cpp","services/lobby/src/LobbyAuthority.cpp"];
const analyses={};
for(const file of files){
 const text=fs.readFileSync(root+"\\"+file.replaceAll("/","\\"),"utf8");
 const normal=defaults.analyzeFileStrict(file,text);
 const explicit=forced.analyzeFileStrict(file,text);
 analyses[file]={sha256:sha(Buffer.from(text,"utf8")),default:normal,explicitCpp:explicit};
}
const after=Object.fromEntries(baselineFiles.filter(p=>fs.existsSync(p)).map(p=>[p,sha(fs.readFileSync(p))]));
const report={operation:"Scratch official API language-id adapter routing probe only; not graph synchronization/publication",
 sourceCommit:"11d8f0d9cf9f3ba35e56ff1a6af9afc8072f3d28",baselineCommit:"b51956d9053cf06b0daa23b552409441b8603bc8",
 node:process.version,pluginRoot,coreDistSha:sha(fs.readFileSync(path.join(pluginRoot,"packages/core/dist/index.js"))),
 originalConfigs:[c,cpp],scratchConfigs:[cppWithHeader],api:"new TreeSitterPlugin([{...builtinLanguageConfigs.find(c=>c.id==='cpp'),extensions:[...cpp.extensions,'.h']}]); await init(); analyzeFileStrict(realPath,content)",
 analyses,baselineBefore:before,baselineAfter:after,baselinePreserved:JSON.stringify(before)===JSON.stringify(after),
 limitations:["Official C and C++ configurations use the same tree-sitter-cpp WASM; the language id selects coverage adapter routing.",
 "Strict succeeded means parse/extraction succeeded, not complete symbol coverage or graph relationship validation.",
 "No plugin/graph/project-language-config edits; C++ scratch .h mapping is not installed globally.",
 "No full base/head symbol comparison, full graph assembly/schema validation, or graph publication performed."]};
fs.writeFileSync(dest,JSON.stringify(report,null,2)+"\n");
console.log(JSON.stringify({report:dest,baselinePreserved:report.baselinePreserved,summary:Object.fromEntries(Object.entries(analyses).map(([f,v])=>[f,{default:{status:v.default.status,language:v.default.language,gapCount:v.default.symbolEvidence?.coverage?.gaps?.length},explicitCpp:{status:v.explicitCpp.status,language:v.explicitCpp.language,gapCount:v.explicitCpp.symbolEvidence?.coverage?.gaps?.length}}]))}));