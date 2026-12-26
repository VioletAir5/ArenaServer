from pathlib import Path
p=Path('tests/runtime/ConfigDiscoveryIntegrationTest.py');s=p.read_text();marker="        report['failure_locations'] = trace\n";assert marker in s
s=s.replace(marker,marker+'''        fields = ('ready', 'config_version', 'dependency_ready', 'probe_version', 'probe_error',
            'worker', 'pool', 'methods', 'completions', 'admission_rejected', 'inflight')
        observations = {}
        for node in test.nodes:
            try:
                body = node.health()[1]
                observations[node.name] = {name:body[name] for name in fields if name in body}
            except Exception as inspection:
                observations[node.name] = dict(observation_error=type(inspection).__name__)
        for role in ('auth', 'lobby', 'gateway'):
            try:
                body = health_http(test.ports[role+'-health'])[1]
                observations[role] = {name:body[name] for name in fields if name in body}
            except Exception as inspection:
                observations[role] = dict(observation_error=type(inspection).__name__)
        report['failure_health_observations'] = observations
''',1);p.write_text(s)