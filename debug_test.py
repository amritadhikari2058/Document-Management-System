#!/usr/bin/env python
import subprocess
import sys
import re

# Run just the specific test
result = subprocess.run(
    [sys.executable, "manage.py", "test", "apps.documents.tests.LifecycleTests.test_draft_can_be_submitted_by_authorized_user", "--verbosity", "2", "--keepdb"],
    capture_output=True,
    text=True,
    cwd="C:\\Local Disk D\\Document Management System"
)

print(result.stdout)
print("---STDERR---")
print(result.stderr)
