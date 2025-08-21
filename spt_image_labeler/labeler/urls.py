from django.urls import path
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.conf import settings
from django.conf.urls.static import static
from django.views.generic import TemplateView
from . import views
from django.contrib.admin.views.decorators import staff_member_required
from .views import export_project_yolov5
from .views import (
    HomeView,
    ProjectFromTemplateView,
    make_template,
    SignUpView
)

app_name = 'labeler'

urlpatterns = [
    # Home
    path('', HomeView.as_view(), name='home'),

    # Authentication (app-level)
    path('signup/', SignUpView.as_view(
        template_name='labeler/auth/signup.html'
    ), name='signup'),

    path('login/', auth_views.LoginView.as_view(
        template_name='labeler/auth/login.html',
        redirect_authenticated_user=True,
        extra_context={'next': 'labeler:project_list'}
    ), name='login'),

    path('logout/', auth_views.LogoutView.as_view(
        template_name='labeler/auth/logout.html',
        next_page=None,  # Stay on confirmation page
        http_method_names=['get', 'post']  # ✅ Allow GET and POST
    ), name='logout'),

    # Project URLs
    path('projects/', 
        login_required(views.ProjectListView.as_view()), 
        name='project_list'),
        
    path('project/create/', 
        login_required(views.ProjectCreateView.as_view()), 
        name='project_create'),
        
    path('project/<int:pk>/', 
        login_required(views.ProjectDetailView.as_view()), 
        name='project_detail'),
        
    path('project/<int:pk>/update/', 
        login_required(views.ProjectUpdateView.as_view()), 
        name='project_update'),
        
    path('project/<int:pk>/delete/', 
        login_required(views.ProjectDeleteView.as_view()), 
        name='project_delete'),
        
    path('projects/new/from/<int:template_pk>/', 
        login_required(ProjectFromTemplateView.as_view()), 
        name='project_from_template'),
        
    path('projects/<int:pk>/template-toggle/', 
        login_required(make_template), 
        name='make_template'),

    # Image URLs
    path('project/<int:project_pk>/upload-images/', 
        login_required(views.image_upload), 
        name='image_upload'),
        
    path('image/<int:pk>/', 
        login_required(views.ImageDetailView.as_view()), 
        name='image_detail'),
        
    path('image/<int:pk>/delete/', 
        login_required(views.delete_image), 
        name='delete_image'),

    # Annotation URLs
    path('image/<int:image_pk>/save-annotations/', 
        login_required(views.save_annotations), 
        name='save_annotations'),
        
    path('image/<int:image_pk>/auto-detect/', 
        login_required(views.auto_detect), 
        name='auto_detect'),

    # Label URLs
    path('project/<int:project_pk>/label/create/', 
        login_required(views.LabelCreateView.as_view()), 
        name='label_create'),
        
    path('label/<int:pk>/update/', 
        login_required(views.LabelUpdateView.as_view()), 
        name='label_update'),
        
    path('label/<int:pk>/delete/', 
        login_required(views.LabelDeleteView.as_view()), 
        name='label_delete'),

    # API Endpoints
    path('api/image/<int:pk>/dimensions/', 
        login_required(views.get_image_dimensions), 
        name='image_dimensions'),
        
    path('project/<int:pk>/upload-model/', 
        login_required(views.upload_model), 
        name='upload_model'),
        
    # path('project/<int:pk>/upload-large-model/', 
    #     login_required(views.upload_large_model), 
    #     name='upload_large_model'),
    path('projects/<int:pk>/upload-model/', 
        login_required(views.upload_model), 
        name='upload_model'),
        
    path('projects/<int:pk>/upload-large-model/', 
        login_required(views.upload_large_model), 
        name='upload_large_model'),
    #path('images/<int:image_pk>/compare/', views.compare_detections, name='compare_detections'),
    path('images/<int:image_pk>/compare/', views.compare_annotations_view, name='compare_annotations'),
    #path('admin/export-yolov5/<int:project_id>/', export_project_yolov5, name='export_yolov5'), 
    path('admin/export-yolov5/<int:project_id>/', staff_member_required(export_project_yolov5),name='export_yolov5'),
    path('projects/<int:pk>/upload-model/',login_required(views.upload_model),name='upload_model'),   
    #path('admin/export-yolov5/<int:project_id>/',staff_member_required(export_project_yolov5),name='export_yolov5'),
    path('project/create-from-template/',login_required(views.ProjectFromTemplateView.as_view()),name='project_from_template'),
    path('projects/create-from-template/',login_required(views.ProjectFromTemplateView.as_view()),name='project_from_template'),
    path('projects/create-from-template/<int:template_pk>/',login_required(views.ProjectFromTemplateView.as_view()),name='project_from_template'),
]

# Development-only media/static
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
