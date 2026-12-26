from pathlib import Path
p=Path('services/storage/server.py'); s=p.read_text(); s=s.replace('_ID_NAMESPACE = UUID(', 'READINESS_PROBE_SECONDS = .25\nREADINESS_MAX_AGE_SECONDS = .5\n\n_ID_NAMESPACE = UUID(',1); s=s.replace('self._runtime_intent = None','self._runtime_readiness = None',1)
s=s.replace('''        if self._runtime_intent is not None and not self._runtime_intent():
            raise RpcError(UNAVAILABLE, retryable=True)
        try:''','''        context.check()
        if self._runtime_readiness is not None:
            if not self._runtime_readiness():
                raise RpcError(UNAVAILABLE, retryable=True)
            return b""
        try:''',1)
s=s.replace('''        self._dependency_version = -1
''','''        self._dependency_version = -1
        self._dependency_checked_at = None
''',1)
old='''    def operator_ready(self):
        snapshot = self.snapshot()
        if self.draining or snapshot is not None and not snapshot.desired_ready:
            return False
        own_node = next((node for node in snapshot.nodes
            if node.service=='storage' and node.id==self.node_id),None) if snapshot is not None else None
        return own_node is None or own_node.ready

    def ready(self):
        return self.operator_ready() and self._dependency and self._dependency_version == self.version()
'''; new='''    def _operator_ready(self, snapshot):
        if self.draining or snapshot is not None and not snapshot.desired_ready:
            return False
        own_node = next((node for node in snapshot.nodes
            if node.service=='storage' and node.id==self.node_id),None) if snapshot is not None else None
        return own_node is None or own_node.ready

    def operator_ready(self):
        return self._operator_ready(self.snapshot())

    def _ready_for(self, snapshot):
        version = snapshot.version if snapshot is not None else 0
        checked = self._dependency_checked_at
        return (self._operator_ready(snapshot) and self._dependency
            and self._dependency_version == version and checked is not None
            and 0 <= time.monotonic()-checked < READINESS_MAX_AGE_SECONDS)

    def ready(self):
        return self._ready_for(self.snapshot())
'''; assert old in s; s=s.replace(old,new,1)
s=s.replace("return dict(service='storage',node_id=self.node_id,config_version=self.version(),", "return dict(service='storage',node_id=self.node_id,config_version=snapshot.version if snapshot is not None else 0,",1); s=s.replace("draining=self.draining,ready=self.ready(),alive=True,", "draining=self.draining,ready=self._ready_for(snapshot),alive=True,",1)
s=s.replace("context = Context(self._sequence,'storage-readiness',time.monotonic()+.25,'')", "context = Context(self._sequence,'storage-readiness',time.monotonic()+READINESS_PROBE_SECONDS,'')",1)
s=s.replace('''                self._dependency,self._dependency_version = healthy,version
                if healthy:''','''                self._dependency,self._dependency_version = healthy,version
                self._dependency_checked_at = time.monotonic()
                if healthy:''',1)
s=s.replace('await asyncio.sleep(max(0,.25-(time.monotonic()-started)))','await asyncio.sleep(max(0,READINESS_PROBE_SECONDS-(time.monotonic()-started)))',1)
s=s.replace('service._runtime_intent = runtime.operator_ready','service._runtime_readiness = runtime.ready',1)
p.write_text(s)