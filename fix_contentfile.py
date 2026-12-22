#!/usr/bin/env python
with open('C:\\Local Disk D\\Document Management System\\apps\\documents\\tests.py', 'r') as f:
    content = f.read()

# Replace ContentFile with encoded version  
content = content.replace(
    'file=ContentFile("initial.pdf", name="initial.pdf"),',
    'file=ContentFile("initial.pdf".encode(), name="initial.pdf"),'
)

with open('C:\\Local Disk D\\Document Management System\\apps\\documents\\tests.py', 'w') as f:
    f.write(content)
print('Fixed ContentFile encoding')
