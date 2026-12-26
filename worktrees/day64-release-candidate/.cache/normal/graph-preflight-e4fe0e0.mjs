import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';

const root = process.cwd();
const main = path.resolve(root, '../../..');
const output = path.join(root, '.cache/normal');
const input = JSON.parse(fs.readFileSync(path.join(output, 'graph-preflight-e4fe0e0-input.json')));
const hash = value => crypto.createHash('sha256').update(value).digest('hex');
const previous = {};
for (const [relative, digest] of Object.entries(input.priorReports)) {
  const raw = fs.readFileSync(path.join(main, '.cache', relative));
  if (hash(raw) !== digest) throw Error('prior report changed');
  const {analyses} = JSON.parse(raw);
  for (const [file, record] of Object.entries(analyses)) {
    const index = previous[file] ??= new Map();
    index.set(record.sha256 ?? 'deleted', record);
  }
}
const preserved = () => Object.fromEntries(['config.json', 'meta.json', 'knowledge-graph.json']
  .map(name => [name, hash(fs.readFileSync(path.join(main, '.ua', name)))]));
const priorGraph = preserved();
const retainedConfig = JSON.parse(fs.readFileSync(path.join(main, '.ua/config.json')));
const core = await import('file:///C:/Users/wuzhitao/Documents/Codex/tools/Understand-Anything-codex/understand-anything-plugin/packages/core/dist/index.js');
const parser = new core.TreeSitterPlugin(core.builtinLanguageConfigs
  .filter(config => ['cpp', 'python'].includes(config.id))
  .map(config => config.id === 'cpp' ? {...config, extensions: [...config.extensions, '.h']} : config));
await parser.init();
const analyses = {}, fresh = [], reused = [];
for (const {status, path: file} of input.changedFiles) {
  if (!/\.(cpp|h|py)$/.test(file)) continue;
  if (status === 'D') {
    analyses[file] = {deleted: true};
    continue;
  }
  const source = fs.readFileSync(path.join(root, file));
  const digest = hash(source);
  if (digest !== input.sourcePins[file]) throw Error('source changed');
  if (previous[file]?.has(digest)) {
    analyses[file] = previous[file].get(digest);
    reused.push(file);
  } else {
    analyses[file] = {sha256: digest, evidence: parser.analyzeFileStrict(file, source.toString('utf8'))};
    fresh.push(file);
  }
}
for (const [file, digest] of Object.entries(input.sourcePins))
  if (hash(fs.readFileSync(path.join(root, file))) !== digest) throw Error('source changed during analysis');
const counts = {};
for (const record of Object.values(analyses)) {
  const status = record.deleted ? 'deleted' : record.evidence.status;
  counts[status] = (counts[status] ?? 0) + 1;
}
const baselinePreserved = JSON.stringify(priorGraph) === JSON.stringify(preserved());
if (!baselinePreserved) throw Error('baseline changed during read-only preflight');
const status = counts.failed ? 'failed/pending' : 'preflight-only/pending';
const report = {status, sourceCommit:input.sourceCommit, baselineCommit:input.baselineCommit,
  retainedConfig, statusCounts:counts, baselinePreserved, fresh, reused, analyses};
fs.writeFileSync(path.join(output, 'graph-preflight-e4fe0e0.json'), JSON.stringify(report, null, 2) + '\n');
console.log(JSON.stringify({status, sourceCommit:report.sourceCommit, counts,
  fresh:fresh.length, reused:reused.length, baselinePreserved}));
