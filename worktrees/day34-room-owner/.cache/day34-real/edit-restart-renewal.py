from pathlib import Path
p=Path('tests/lobby/ServiceRestartAcceptanceTest.py')
s=p.read_text()
s=s.replace('import hashlib\n','import hashlib\nimport hmac\n',1)
s=s.replace('    history_missing_ns: int | None = None\n','    history_missing_ns: int | None = None\n    credential_expiry: int = 0\n    login_complete: bool = False\n    renewal: dict | None = None\n',1)
s=s.replace("            if '/transaction/' in identity and identity.endswith('/4'):","            if identity.startswith('final/status/'):\n                operation['credential_contract'] = ('Before the signed 300-second credential has 60 seconds left, '\n                    'complete a real TOKEN handoff with the same session/room/membership and acknowledged inputs; '\n                    'every failed transport, login or verification attempt remains a raw failure.')\n            if '/transaction/' in identity and identity.endswith('/4'):",1)
s=s.replace("plan_version='day33-fixed-1666-validated-results-strict-failure-deadline-v4'","plan_version='day33-fixed-1666-validated-results-strict-failure-deadline-v5'",1)
s=s.replace("            final_phase_observations=[], ticket_history_observations=[], ticket_history_policy=dict(","            token_renewals=[], token_renewal_policy=dict(lifetime_seconds=300, before_expiry_seconds=60,\n                max_attempts=40, raw_attempt_timeout_ms=1000, fixed_logical_denominator=1666,\n                operation='Credential maintenance is a required sub-contract of its original business operation; '\n                          'it does not add successes to the availability denominator.'),\n            final_phase_observations=[], ticket_history_observations=[], ticket_history_policy=dict(",1)
old='    def login_once(self, player, logical, deadline, *, baseline=False):\n        try:\n'
new='''    def credential_expiry(self, grant):
        """Validate issuer output without retaining credentials in evidence."""
        try:
            token = grant['token'].decode('ascii')
            parts = token.split('.')
            require(len(parts) == 3 and len(token) <= 4096, 'invalid credential encoding')
            def decode(value):
                return base64.urlsafe_b64decode(value + '=' * ((4 - len(value) % 4) % 4))
            signature = hmac.new(self.signer_key.encode(), '.'.join(parts[:2]).encode(), hashlib.sha256).digest()
            require(hmac.compare_digest(decode(parts[2]), signature), 'credential signature mismatch')
            header, payload = (json.loads(decode(value)) for value in parts[:2])
            require(header == dict(alg='HS256', typ='JWT') and
                    payload.get('iss') == 'arena-auth' and payload.get('aud') == 'arena-gateway' and
                    payload.get('sub') == str(grant['player']) and payload.get('epoch') == str(grant['epoch']),
                    'credential identity or profile changed')
            require(all(type(payload.get(key)) is int for key in ('iat', 'nbf', 'exp')) and
                    payload['iat'] == payload['nbf'] <= time.time() < payload['exp'] and
                    payload['exp'] - payload['iat'] == 300, 'production credential lifetime changed')
            return payload['exp']
        except InvariantFailure:
            raise
        except (KeyError, TypeError, ValueError, UnicodeError):
            raise InvariantFailure('invalid credential issuer output') from None

    @staticmethod
    def begin_token_login(player):
        player.operation = LoginOperation(os.urandom(16).hex().encode(), player.grant['token'],
                                          b'', True, player.grant['epoch'])
        player.login_complete = False

    def renew_due(self, player, logical, deadline, *, forced=False):
        now = time.time()
        if player.renewal is None:
            if not forced and player.credential_expiry - now > 60:
                return
            require(player.credential_expiry > now, 'credential renewal started after expiry')
            player.renewal = dict(logical=logical, player=player.identity, websocket=player.websocket,
                started=time.monotonic(), previous_expiry=player.credential_expiry,
                previous_epoch=player.grant['epoch'], attempts=0, status='running', forced=forced)
            with self.lock:
                self.report['token_renewals'].append(player.renewal)
            self.begin_token_login(player)
            self.close_peer(player)
        row = player.renewal
        require(row['attempts'] < 40, 'credential renewal exhausted its finite attempt budget')
        row['attempts'] += 1
        # Keep this proof and nonce until login AND its room verification complete.
        # An unknown ACK must not turn into a second logical login operation.
        self.login_once(player, logical, deadline)
        require(player.credential_expiry >= row['previous_expiry'] and
                (row['forced'] or player.credential_expiry > row['previous_expiry']),
                'credential renewal did not refresh expiry')
        row.update(status='succeeded', finished=time.monotonic(), renewed_expiry=player.credential_expiry,
            renewed_epoch=player.grant['epoch'], logical_session_preserved=True,
            room_membership_and_acknowledged_inputs_verified=True)
        player.renewal = None

    def login_once(self, player, logical, deadline, *, baseline=False):
        if player.login_complete and not baseline:
            self.begin_token_login(player)
        try:
'''
assert old in s
s=s.replace(old,new,1)
s=s.replace("            player.grant = grant\n", "            player.credential_expiry = self.credential_expiry(grant)\n            player.grant = grant\n",1)
s=s.replace("            return grant\n        except TransientFailure:","            player.login_complete = True\n            return grant\n        except TransientFailure:",1)
s=s.replace("    def business(self, player, logical, kind, deadline, action):\n        try:\n", "    def business(self, player, logical, kind, deadline, action):\n        try:\n            self.renew_due(player, logical, deadline)\n",1)
s=s.replace("            player.operation = LoginOperation(os.urandom(16).hex().encode(), player.grant['token'],\n                                              b'', True, player.grant['epoch'])\n", "            self.begin_token_login(player)\n",1)
s=s.replace("            not self.report['failed_attempt_deadline_violations'])", "            not self.report['failed_attempt_deadline_violations'] and\n            all(row['status'] == 'succeeded' for row in self.report['token_renewals']))",1)
p.write_text(s)
import ast
ast.parse(s)
print('edited restart acceptance; AST valid')