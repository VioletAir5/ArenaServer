from pathlib import Path
p=Path('tests/lobby/RoomMigrationProcessTest.py');s=p.read_text()
a="        self.report['latency']=dict(definition='first start RPC -> first public target-owner durable tick ACK',"
b="        self.report['resource_sampled_max']={role:{metric:max(\n            sample['roles'][role][metric] for sample in self.report['physical_process_samples'])\n            for metric in ('fd','sockets','rss_bytes')} for role in self.children}\n        self.report['rpc_rejection_counts']={str(status):sum(row['status'] == status\n            for row in self.report['admin_rpc']) for status in (7,10)}\n        self.report['migration_directions']=dict(Counter(row['source']+'->'+row['target'] for row in self.rooms))\n        self.report['latency']=dict(definition='first start RPC -> first public target-owner durable tick ACK',"
assert s.count(a)==1;s=s.replace(a,b)
p.write_text(s)