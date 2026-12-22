import subprocess, sys, re

result = subprocess.run(
    ['python', 'manage.py', 'test', 'apps.documents.tests.LifecycleTests', '--verbosity', '2', '--keepdb'],
    capture_output=True, text=True, cwd='C:\\Local Disk D\\Document Management System'
)

output = result.stdout + result.stderr
match = re.search(r'Ran (\d+) tests', output)
if match:
    n = int(match.group(1))
    print(f'Total: {n} tests')
else:
    print('Could not find test count')

for line in output.split('\n'):
    if 'FAIL' in line or 'ERROR' in line or 'OK' in line:
        print(line)