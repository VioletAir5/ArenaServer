from pathlib import Path
p=Path('tests/lobby/ServiceStackFixture.py')
s=p.read_text()
a="        self.children['lobby'].start(); self.children['gateway'].start()\n\n\n    def connect"
b="        self.children['lobby'].start(); self.children['gateway'].start()\n        self.sample('six-process-stack-ready')\n\n\n    def connect"
assert s.count(a)==1
s=s.replace(a,b)
p.write_text(s)
p=Path('tests/runtime/ConfigDiscoveryIntegrationTest.py')
s=p.read_text()
a='''        self.report['service_pids']=pids


    def start_gateway'''
b='''        self.report['service_pids']=pids
        self.sample('seven-process-discovery-ready')

    def sample(self, label):
        processes={role:child.process for role,child in self.children.items() if role != 'storage'}
        processes.update({'storage-'+node.name:node.process for node in self.nodes})
        values={}
        for role,process in processes.items():
            require(process is not None and process.poll() is None, role+' missing from physical sample')
            pid=process.pid
            descriptors=list(Path(f'/proc/{pid}/fd').iterdir())
            sockets=0
            for descriptor in descriptors:
                try:
                    sockets+=os.readlink(descriptor).startswith('socket:')
                except FileNotFoundError:
                    pass
            values[role]=dict(pid=pid,fd=len(descriptors),sockets=sockets,
                rss_bytes=int(Path(f'/proc/{pid}/statm').read_text().split()[1])*os.sysconf('SC_PAGE_SIZE'),
                start_ticks=int(Path(f'/proc/{pid}/stat').read_text().rpartition(')')[2].split()[19]),
                executable=os.readlink(f'/proc/{pid}/exe'))
        require(len(values) == 7,'physical discovery resource denominator changed')
        self.report['physical_process_samples'].append(dict(label=label,at=time.monotonic(),roles=values))
        return {role:value['pid'] for role,value in values.items()}


    def start_gateway'''
assert s.count(a)==1
s=s.replace(a,b)
p.write_text(s)