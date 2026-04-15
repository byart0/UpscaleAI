from django.contrib import admin
from .models import AIModel, Job, JobFile

admin.site.register(AIModel)
admin.site.register(Job)
admin.site.register(JobFile)
