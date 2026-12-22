#!/usr/bin/env python
import subprocess
import sys

result = subprocess.run(
    [sys.executable, "manage.py", "test", "apps.documents", "--verbosity", "0", "--keepdb"],
    capture_output=True,
    text=True,
    cwd="C:\\Local Disk D\\Document Management System"
)

print("STDOUT:", result.stdout)
print("STDERR:", result.stderr)
print("RC:", result.returncode)

# Parse the output
import re
data = result.stdout + result.stderr
match = re.search(r'Ran (\d+) tests', data)
n = int(match.group(1)) if match else '?'
errors = re.findall(r'ERROR: (\S+)', data)
failures = re.findall(r'FAIL: (\S+)', data)
from collections import Counter
e = len(errors)
f = len(failures)
e_count = Counter(errors)
f_count = Counter(failures)
print(f'Total: {n}, Passing: {n-e-f}, Errors: {dict(e_count)}, Failures: {dict(f_count)}')
print('Error tests:', errors)
print('Failure tests:', failures)
