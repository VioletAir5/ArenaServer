from pathlib import Path
p=Path('tests/lobby/ServiceStackFixture.py')
s=p.read_text().replace('Shared private Gateway/Auth/Lobby/Storage process lifecycle fixture.', 'Shared private Gateway/Auth/Lobby/Storage and two Room process lifecycle fixture.')
a='''        elif not crash:
            rows=[]'''
b='''        elif not crash:
            rows=[]'''
# The existing Lobby branch is split by the physical child's logical service.
a='''            require(rows and rows[-1].get('state') == 'stopped', 'Lobby stop report missing')
            require(all(rows[-1][key] == 0 for key in ('active','auth_inflight','storage_inflight',
                    'journal_pending','owner_pending')) and rows[-1]['journal_closed'],
                    'Lobby retained actual operations or journal resources at shutdown')'''
b='''            require(rows and rows[-1].get('state') == 'stopped', self.role+' stop report missing')
            if self.role in self.test.room_roles:
                require(rows[-1].get('service') == 'room' and all(rows[-1].get(key) == 0
                        for key in ('active','journal_pending','rpc_active','rpc_peers')) and
                        rows[-1].get('journal_closed') is True,
                        'Room retained physical jobs, RPC peers or journal resources')
                # Retained route/stage counts are durable values, not live RPC loans.
                self.test.report.setdefault('room_shutdowns', []).append(dict(role=self.role, **rows[-1]))
            else:
                require(all(rows[-1].get(key) == 0 for key in ('active','auth_inflight','storage_inflight',
                        'room_inflight','journal_pending','owner_pending')) and rows[-1].get('journal_closed') is True,
                        'Lobby retained actual operations or journal resources at shutdown')'''
assert s.count(a)==1
s=s.replace(a,b)
a='''        self.test.until(lambda:health_http(self.test.ports[self.role+'-health'], '/health/ready')[0] == 200,
                        self.role+' real dependency readiness', 10)'''
b='''        def ready():
            status, health = health_http(self.test.ports[self.role+'-health'], '/health/ready')
            service = 'room' if self.role in self.test.room_roles else self.role
            node_id = self.role if service == 'room' else self.role+'-smoke'
            return status == 200 and health.get('service') == service and health.get('node_id') == node_id
        self.test.until(ready, self.role+' real dependency readiness', 10)'''
assert s.count(a)==1
s=s.replace(a,b)
a='''        self.lobby_token=secrets.token_hex(32)
        self.secrets=(*self.secrets, self.password, self.lobby_token)'''
b='''        self.lobby_token=secrets.token_hex(32)
        self.room_token=secrets.token_hex(32)
        self.room_roles=('room-a','room-b')
        self.secrets=(*self.secrets, self.password, self.lobby_token, self.room_token)
        selected = getattr(args, 'room', None)
        if selected is None:
            selected = Path(args.lobby).resolve().parents[2]/'services/room/worker/ArenaRoom'
        args.room = Path(selected).resolve()
        require(args.room.is_file() and os.access(args.room, os.X_OK), 'real ArenaRoom executable is required')
        with args.room.open('rb') as executable:
            require(executable.read(4) == b'\\x7fELF', 'Room worker must be a real ELF executable')'''
assert s.count(a)==1
s=s.replace(a,b)
s=s.replace('''        for role in ('lobby','lobby-health','gateway','gateway-ws','gateway-health'):''','''        for role in ('lobby','lobby-health','gateway','gateway-ws','gateway-health',
                     *(name for room in self.room_roles for name in (room, room+'-health'))):''')
s=s.replace('''        self.configs.update({role:self.cluster.root/(role+'.json') for role in ('lobby','gateway')})
        self.children.update({role:ServiceChild(self,role) for role in ('lobby','gateway')})''','''        self.configs.update({role:self.cluster.root/(role+'.json') for role in (*self.room_roles,'lobby','gateway')})
        self.children.update({role:ServiceChild(self,role) for role in (*self.room_roles,'lobby','gateway')})''')
s=s.replace("scope='private real four-process test stack'", "scope='private real six-process test stack with two Room owners'")
a='''        return result


    def command(self, role):
        if role in ('auth','storage'):
            return super().command(role)
        environment=self.environment()'''
b='''        result['nodes'].extend(dict(service='room',nodeId=role,host='127.0.0.1',
            port=self.ports[role],ready=True) for role in self.room_roles)
        return result


    def command(self, role):
        if role in ('auth','storage'):
            command, environment = super().command(role)
            if role == 'auth':
                environment = {key:value for key,value in environment.items() if not key.startswith('PG')}
            return command, environment
        if role in self.room_roles:
            allowed=('PATH','LANG','LC_ALL','TZ','ASAN_OPTIONS','LSAN_OPTIONS','UBSAN_OPTIONS')
            environment={name:value for name,value in os.environ.items() if name in allowed}
            environment.update(ARENA_NODE_ID=role, ARENA_HEALTH_PORT=str(self.ports[role+'-health']),
                ARENA_RUNTIME_CONFIG=str(self.configs[role]), ARENA_ROOM_PORT=str(self.ports[role]),
                ARENA_ROOM_STATE_DIR=str(self.cluster.root/role), ARENA_ROOM_TOKEN=self.room_token)
            require(not any(name.startswith('PG') for name in environment) and
                    {name for name in environment if name.startswith('ARENA_')} ==
                    {'ARENA_NODE_ID','ARENA_HEALTH_PORT','ARENA_RUNTIME_CONFIG','ARENA_ROOM_PORT',
                     'ARENA_ROOM_STATE_DIR','ARENA_ROOM_TOKEN'}, 'Room inherited a foreign credential or endpoint')
            return [str(self.args.room)], environment
        environment={key:value for key,value in self.environment().items() if not key.startswith('PG')}'''
assert s.count(a)==1
s=s.replace(a,b)
s=s.replace('''                ARENA_LOBBY_STATE_DIR=str(self.cluster.root/'lobby-state'),''','''                ARENA_LOBBY_STATE_DIR=str(self.cluster.root/'lobby-state'),
                ARENA_ROOM_TOKEN=self.room_token,
                ARENA_ROOM_NODES=json.dumps([dict(nodeId=node,host='127.0.0.1',port=self.ports[node])
                                            for node in self.room_roles], separators=(',',':')),''')
s=s.replace('''        self.children['lobby'].start(); self.children['gateway'].start()''','''        for role in self.room_roles:
            self.children[role].start()
        self.children['lobby'].start(); self.children['gateway'].start()''')
a='''            values[role]=dict(pid=pid,fd=len(descriptors),sockets=sockets,
                             executable=os.readlink(f'/proc/{pid}/exe'))'''
b='''            rss=int(Path(f'/proc/{pid}/statm').read_text().split()[1])*os.sysconf('SC_PAGE_SIZE')
            birth=int(Path(f'/proc/{pid}/stat').read_text().rpartition(')')[2].split()[19])
            values[role]=dict(pid=pid,start_ticks=birth,fd=len(descriptors),sockets=sockets,rss_bytes=rss,
                             service='room' if role in self.room_roles else role,
                             node_id=role if role in self.room_roles else role+'-smoke',
                             executable=os.readlink(f'/proc/{pid}/exe'))'''
assert s.count(a)==1
s=s.replace(a,b)
s=s.replace("for role in ('gateway','lobby'):","for role in ('gateway','lobby',*reversed(self.room_roles)):")
p.write_text(s)
p=Path('tools/runtime/RunServices.py')
s=p.read_text().replace('c in "-_ .".replace(" ", "")','c in "-_."')
p.write_text(s)