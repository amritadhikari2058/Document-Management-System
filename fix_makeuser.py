with open('C:\\Local Disk D\\Document Management System\\apps\\documents\\tests.py', 'r') as f:
    content = f.read()

# Replace _make_user with proper create_user
old = 'cls.staff_admin = _make_user(\n            "staff.test", is_active=True, is_staff=True\n        )'
new = '''cls.staff_admin = get_user_model().objects.create_user(
            username="staff.test",
            password=PASSWORD,
            is_active=True,
            is_staff=True,
        )'''

if old in content:
    content = content.replace(old, new)
    with open('C:\\Local Disk D\\Document Management System\\apps\\documents\\tests.py', 'w') as f:
        f.write(content)
    print('Fixed _make_user reference')
else:
    print('Pattern not found')
    # Try to find what's there
    idx = content.find('cls.staff_admin')
    if idx >= 0:
        print('Found staff_admin at position', idx)
        print(content[idx:idx+100])
