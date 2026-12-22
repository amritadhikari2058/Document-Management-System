#!/usr/bin/env python
with open('C:\\Local Disk D\\Document Management System\\apps\\documents\\services.py', 'r') as f:
    content = f.read()

idx = content.find('def release_revision')
if idx >= 0:
    start = max(0, idx)
    end = min(len(content), idx + 200)
    print(content[start:end])
else:
    print('release_revision function not found')
