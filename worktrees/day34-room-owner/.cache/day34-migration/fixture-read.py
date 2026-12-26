import subprocess
for pattern in ['ServiceStackFixture','RunServices.py','from PersistentGatewayTest import','PersistentGateway.Acceptance']:
    result=subprocess.run(['rg','-n','--glob','*.py',pattern,'tests','tools'],text=True,capture_output=True)
    print('PATTERN',pattern)
    print(result.stdout)