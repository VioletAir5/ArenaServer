from pathlib import Path
p=Path('tests/runtime/ConfigDiscoveryIntegrationTest.py');s=p.read_text();s=s.replace('''        peer = self.connect()
        lock = self.lock_accounts()
        try:
            with ThreadPoolExecutor(max_workers=1) as workers:
                pending = workers.submit(peer.login)''','''        peer = self.connect()
        lock = self.lock_accounts()
        self.report['route_switch_stage'] = 'old_login_entering_account_lock'
        try:
            with ThreadPoolExecutor(max_workers=1) as workers:
                pending = workers.submit(peer.login)''',1)
s=s.replace('''                    self.wait_account_barrier(a,count(before[0],'account.find'))
                    write_config''','''                    self.wait_account_barrier(a,count(before[0],'account.find'))
                    self.report['route_switch_stage'] = 'old_lookup_admitted_before_quiesce'
                    write_config''',1)
s=s.replace('''                    switch = self.publish(self.next_manifest(1),wait_ready=False)
                    lock.rollback()
                    require(pending.result''','''                    switch = self.publish(self.next_manifest(1),wait_ready=False)
                    self.report['route_switch_stage'] = 'old_admitted_login_result_after_publication'
                    lock.rollback()
                    require(pending.result''',1)
s=s.replace('''        fresh = self.connect()
        require(fresh.login(b'bob')''','''        fresh = self.connect()
        self.report['route_switch_stage'] = 'new_login_on_replacement'
        require(fresh.login(b'bob')''',1)
s=s.replace('''        result = self.play(b)
        burned=self.exhaust_reserved_ids''','''        self.report['route_switch_stage'] = 'full_match_on_replacement'
        result = self.play(b)
        self.report['route_switch_stage'] = 'durable_id_replenishment_on_replacement'
        burned=self.exhaust_reserved_ids''',1)
s=s.replace('''        report.update(passed=False,error=f'{type(error).__name__}: {error}')
        if test.gateway''','''        report.update(passed=False,error=f'{type(error).__name__}: {error}')
        trace = []
        frame = error.__traceback__
        while frame is not None:
            trace.append(dict(file=Path(frame.tb_frame.f_code.co_filename).name,
                line=frame.tb_lineno, function=frame.tb_frame.f_code.co_name))
            frame = frame.tb_next
        report['failure_locations'] = trace
        if test.gateway''',1)
p.write_text(s)