from django.urls import path

from core import deputy_views

app_name = 'deputy'

# Identifiers in these paths are a ClassLevel uuid or a student uuid.
urlpatterns = [
    path('', deputy_views.landing, name='landing'),
    path('register/', deputy_views.register_student, name='register'),
    path('class-lists/', deputy_views.class_lists, name='class_lists'),
    path('boarders/', deputy_views.boarders, name='boarders'),
    path('students/<uuid:student_id>/', deputy_views.student_detail, name='student'),
    path('students/<uuid:student_id>/edit/', deputy_views.edit_student, name='student_edit'),
    path('students/<uuid:student_id>/leave/', deputy_views.leave_student, name='student_leave'),
]
