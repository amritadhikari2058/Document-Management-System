import django
import os
os.environ['DJANGO_SETTINGS_MODULE'] = 'config.settings'
django.setup()
from django.contrib.auth import get_user_model
User = get_user_model()

# Check various users
for username in ['sysadmin', 'dms.admin', 'author.qa', 'controller']:
    try:
        u = User.objects.get(username=username)
        print(f"{username}: is_staff={u.is_staff}, is_superuser={u.is_superuser}")
    except User.DoesNotExist:
        print(f"{username}: not found")
