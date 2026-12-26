from pathlib import Path
p=Path('tools/runtime/RunServices.py')
s=p.read_text().replace('Run the real four-service stack', 'Run the real service stack with two default Room worker processes')
s=s.replace('''          "ARENA_AUTH_TOKEN", "ARENA_LOBBY_TOKEN")''','''          "ARENA_AUTH_TOKEN", "ARENA_LOBBY_TOKEN", "ARENA_ROOM_TOKEN")''')
s=s.replace('''    "storage": {},''','''    "storage": {},
    "room": {"ARENA_ROOM_MAX_INFLIGHT": 256, "ARENA_ROOM_MAX_ROOMS": 16384,
             "ARENA_ROOM_MAX_STAGES": 16384, "ARENA_ROOM_MAX_CACHE_BYTES": 16 * 1024 * 1024},''')
s=s.replace('''class ChildSpec:
    role: str
    command:''','''class ChildSpec:
    role: str  # Physical process name and lifetime restart-budget key.
    service: str  # Logical RPC/health target service.
    node_id: str
    command:''')
a='''    parser.add_argument("--storage-workers", default="4")'''
b='''    parser.add_argument("--room-bin", type=Path,
                        help="defaults to BUILD/services/room/worker/ArenaRoom")
    parser.add_argument("--room-node", action="append", default=[], metavar="NODE_ID:PORT",
                        help="1..16 Room nodes; default room-a:7103 and room-b:7104")
    parser.add_argument("--room-health-port", action="append", default=[], metavar="NODE_ID:PORT",
                        help="per-node health port; defaults to its RPC port plus 10000")
    parser.add_argument("--room-runtime-config", type=Path)
    parser.add_argument("--storage-workers", default="4")'''
assert s.count(a)==1
s=s.replace(a,b)
a='''def configuration(args, environment):'''
b='''def room_nodes(args):
    """Parse bounded physical node identities independently of logical Room."""
    requested = args.room_node or ["room-a:7103", "room-b:7104"]
    if not 1 <= len(requested) <= 16 or len(args.room_health_port) > 16:
        raise ConfigurationError("Room node count must be between one and sixteen")
    def pair(text):
        name, separator, port = text.rpartition(":")
        if not separator or not name or len(name) > 64 or name in (*ROLES, "supervisor", ".", "..") or \\
                not all(c.isascii() and (c.isalnum() or c in "-_ .".replace(" ", "")) for c in name):
            raise ConfigurationError("invalid Room node identity")
        return name, bounded_int(port, 65535, "Room node port")
    nodes = dict()
    for text in requested:
        name, port = pair(text)
        if name in nodes:
            raise ConfigurationError("duplicate Room node identity")
        nodes[name] = port
    health = dict()
    for text in args.room_health_port:
        name, port = pair(text)
        if name not in nodes or name in health:
            raise ConfigurationError("unknown or duplicate Room health identity")
        health[name] = port
    for name, port in nodes.items():
        if name not in health:
            if port > 55535:
                raise ConfigurationError("high Room RPC ports require explicit health ports")
            health[name] = port + 10000
    return nodes, health


def configuration(args, environment):'''
assert s.count(a)==1
s=s.replace(a,b)
s=s.replace('''                "gateway": build / "services/gateway/app/ArenaServer"}''','''                "gateway": build / "services/gateway/app/ArenaServer",
                "room": args.room_bin or build / "services/room/worker/ArenaRoom"}''')
a='''    all_ports = (*ports.values(), *health.values())'''
b='''    nodes, room_health = room_nodes(args)
    ports.update(nodes)
    health.update(room_health)
    all_ports = (*ports.values(), *health.values())'''
assert s.count(a)==1
s=s.replace(a,b)
a='''    specs = []
    for role in ROLES:
        runtime = runtime_file(getattr(args, role + "_runtime_config"), role)
        child = dict(base, ARENA_NODE_ID=role, ARENA_HEALTH_PORT=str(health[role]))'''
b='''    specs = []
    for role in ("storage", "auth", *nodes, "lobby", "gateway"):
        service = "room" if role in nodes else role
        runtime = runtime_file(getattr(args, service + "_runtime_config"), role)
        child = dict(base, ARENA_NODE_ID=role, ARENA_HEALTH_PORT=str(health[role]))'''
assert s.count(a)==1
s=s.replace(a,b)
s=s.replace('''        for name, maximum in NUMERIC_ENV[role].items():''','''        for name, maximum in NUMERIC_ENV[service].items():''')
a='''        elif role == "lobby":
            child.update'''
b='''        elif service == "room":
            child.update(ARENA_ROOM_PORT=str(ports[role]),
                         ARENA_ROOM_STATE_DIR=str(state / role),
                         ARENA_ROOM_TOKEN=credentials["ARENA_ROOM_TOKEN"])
            command = (str(binaries["room"]),)
        elif role == "lobby":
            child.update'''
assert s.count(a)==1
s=s.replace(a,b)
s=s.replace('''                         ARENA_LOBBY_STATE_DIR=str(state / "lobby"))''','''                         ARENA_LOBBY_STATE_DIR=str(state / "lobby"),
                         ARENA_ROOM_TOKEN=credentials["ARENA_ROOM_TOKEN"],
                         ARENA_ROOM_NODES=json.dumps([
                             {"nodeId": node, "host": "127.0.0.1", "port": port}
                             for node, port in nodes.items()], separators=(",", ":")))''')
s=s.replace('''        specs.append(ChildSpec(role, command, child, health[role], runtime is not None))''','''        specs.append(ChildSpec(role, service, role, command, child, health[role], runtime is not None))''')
s=s.replace('''def health_body(body, role):''','''def health_body(body, service, node_id=None):''')
s=s.replace('''state.get("service") == role and \\
        state.get("alive") is True and state.get("ready") is True''','''state.get("service") == service and \\
        (node_id is None or state.get("node_id") == node_id) and \\
        state.get("alive") is True and state.get("ready") is True''')
s=s.replace('''def health_ready(port, role, timeout):''','''def health_ready(port, service, timeout, node_id=None):''')
s=s.replace('''return health_body(body, role)''','''return health_body(body, service, node_id)''')
s=s.replace('''        self.role, self.deadline = spec.role, deadline''','''        self.service, self.node_id, self.deadline = spec.service, spec.node_id, deadline''')
s=s.replace('''health_body(self.message, self.role)''','''health_body(self.message, self.service, self.node_id)''')
s=s.replace('''    def emit(self, event, **fields):
        row =''','''    def emit(self, event, **fields):
        if fields.get("role") in self.roles:
            spec = self.roles[fields["role"]].spec
            fields.update(service=spec.service, node_id=spec.node_id)
        row =''')
s=s.replace('''if health_ready(spec.health_port, spec.role,
                            min(remaining, self.settings.probe_timeout)):''','''if health_ready(spec.health_port, spec.service,
                            min(remaining, self.settings.probe_timeout), spec.node_id):''')
s=s.replace('''        ordered = [child for role in reversed(ROLES) for child in reversed(self.children)
                   if child.spec.role == role]''','''        ordered = [child for spec in reversed(self.settings.specs) for child in reversed(self.children)
                   if child.spec.role == spec.role]''')
s=s.replace('''            private_directory(self.settings.state / "lobby")''','''            private_directory(self.settings.state / "lobby")
            for spec in self.settings.specs:
                if spec.service == "room":
                    private_directory(self.settings.state / spec.node_id)''')
p.write_text(s)