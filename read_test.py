with open('C:\\Local Disk D\\Document Management System\\apps\\documents\\tests.py', 'r') as f:
    content = f.read()
idx = content.find('class DocumentRegistryTestCase')
print(content[idx:idx+2000])
