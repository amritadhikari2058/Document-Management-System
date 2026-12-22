import re
with open(r'C:\Local Disk D\Document Management System\apps\documents\views.py', 'r') as f:
    content = f.read()
old = 'class DocumentAccessMixin(LoginRequiredMixin):'
new = 'class DocumentAccessMixin:'
content = content.replace(old, new, 1)
with open(r'C:\Local Disk D\Document Management System\apps\documents\views.py', 'w') as f:
    f.write(content)
print('Done replacing class header')
