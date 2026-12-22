@echo off
cd "C:\Local Disk D\Document Management System"
call .venv\Scripts\activate
python manage.py makemigrations documents --name 0006_document_release_and_effective
pause
