#!/usr/bin/env python
import subprocess, sys

result = subprocess.run(
    [sys.executable, "manage.py", "test", "apps.documents.tests.LifecycleTests", "--verbosity", "2", "--keepdb"],
    capture_output=True, text=True, cwd="C:\\Local Disk D\\Document Management System"
)

print("STDOUT:", result.stdout[-3000:] if len(result.stdout) > 3000 else result.stdout)
print("STDERR:", result.stderr[-2000:] if len(result.stderr) > 2000 else result.stderr)

import re
match = re.search(r'Ran (\d+) tests', result.stdout + result.stderr)
if match:
    n = int(match.group(1))
    print(f"\nTotal: {n} tests")
else:
    print("\nCould not determine test count")