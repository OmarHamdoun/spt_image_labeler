# spt_labeler_web/urls.py
from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static
from django.contrib.auth import views as auth_views
from django.contrib.admin.views.decorators import staff_member_required

from labeler.views import (
    HomeView,
    SignUpView,
    handler404,
    handler500,
    export_project_yolov5,
    upload_model_from_url,   # <-- keep this
)

urlpatterns = [
    path('grappelli/', include('grappelli.urls')),
    path('admin/', admin.site.urls),

    path('accounts/', include([
        path('login/', auth_views.LoginView.as_view(
            template_name='labeler/auth/login.html',
            redirect_authenticated_user=True,
            extra_context={'next': 'labeler:project_list'}
        ), name='login'),
        path('logout/', auth_views.LogoutView.as_view(
            template_name='labeler/auth/logout.html',
            next_page='home'
        ), name='logout'),
        path('signup/', SignUpView.as_view(
            template_name='labeler/auth/signup.html'
        ), name='signup'),
        path('password-reset/', auth_views.PasswordResetView.as_view(
            template_name='labeler/auth/password_reset.html'
        ), name='password_reset'),
        path('password-reset/done/', auth_views.PasswordResetDoneView.as_view(
            template_name='labeler/auth/password_reset_done.html'
        ), name='password_reset_done'),
        path('reset/<uidb64>/<token>/', auth_views.PasswordResetConfirmView.as_view(
            template_name='labeler/auth/password_reset_confirm.html'
        ), name='password_reset_confirm'),
        path('reset/done/', auth_views.PasswordResetCompleteView.as_view(
            template_name='labeler/auth/password_reset_complete.html'
        ), name='password_reset_complete'),
    ])),

    path('', include('labeler.urls')),

    # Import from URL (needed by model_upload.html)
    path('projects/<int:pk>/upload-model-url/', upload_model_from_url, name='upload_model_from_url'),

    # YOLOv5 export
    path('admin/export-yolov5/<int:project_id>/', staff_member_required(export_project_yolov5), name='export_yolov5'),

    path('', HomeView.as_view(), name='home'),
]

handler404 = 'labeler.views.handler404'
handler500 = 'labeler.views.handler500'

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
