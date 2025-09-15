from django.urls import path
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.conf import settings
from django.conf.urls.static import static
from django.contrib.admin.views.decorators import staff_member_required

from . import views
from .views import (
    HomeView,
    ProjectFromTemplateView,
    make_template,
    SignUpView,
)

app_name = 'labeler'

urlpatterns = [
    # Home
    path('', HomeView.as_view(), name='home'),

    # Authentication (app-level shortcuts)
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
        next_page=None,                 # stay on confirmation page
        http_method_names=['get', 'post']
    ), name='logout'),

    # Project URLs
    path('projects/', login_required(views.ProjectListView.as_view()), name='project_list'),
    path('project/create/', login_required(views.ProjectCreateView.as_view()), name='project_create'),
    path('project/<int:pk>/', login_required(views.ProjectDetailView.as_view()), name='project_detail'),
    path('project/<int:pk>/update/', login_required(views.ProjectUpdateView.as_view()), name='project_update'),
    path('project/<int:pk>/delete/', login_required(views.ProjectDeleteView.as_view()), name='project_delete'),

    # Create from template & toggling template flag
    path('projects/new/from/<int:template_pk>/', login_required(ProjectFromTemplateView.as_view()), name='project_from_template'),
    path('projects/<int:pk>/template-toggle/', login_required(make_template), name='make_template'),

    # (Optional legacy aliases — keep if your UI links to them)
    path('project/create-from-template/', login_required(ProjectFromTemplateView.as_view()), name='project_from_template_legacy1'),
    path('projects/create-from-template/', login_required(ProjectFromTemplateView.as_view()), name='project_from_template_legacy2'),
    path('projects/create-from-template/<int:template_pk>/', login_required(ProjectFromTemplateView.as_view()), name='project_from_template_legacy3'),

    # Image URLs
    path('project/<int:project_pk>/upload-images/', login_required(views.image_upload), name='image_upload'),
    path('image/<int:pk>/', login_required(views.ImageDetailView.as_view()), name='image_detail'),
    path('image/<int:pk>/delete/', login_required(views.delete_image), name='delete_image'),

    # Annotation URLs
    path('image/<int:image_pk>/save-annotations/', login_required(views.save_annotations), name='save_annotations'),
    path('image/<int:image_pk>/auto-detect/', login_required(views.auto_detect), name='auto_detect'),

    # Label URLs
    path('project/<int:project_pk>/label/create/', login_required(views.LabelCreateView.as_view()), name='label_create'),
    path('label/<int:pk>/update/', login_required(views.LabelUpdateView.as_view()), name='label_update'),
    path('label/<int:pk>/delete/', login_required(views.LabelDeleteView.as_view()), name='label_delete'),

    # API / Model uploads
    path('api/image/<int:pk>/dimensions/', login_required(views.get_image_dimensions), name='image_dimensions'),
    path('projects/<int:pk>/upload-model/', login_required(views.upload_model), name='upload_model'),
    path('projects/<int:pk>/upload-large-model/', login_required(views.upload_large_model), name='upload_large_model'),

    # Compare annotations
    path('images/<int:image_pk>/compare/', login_required(views.compare_annotations_view), name='compare_annotations'),
    path('project/<int:project_pk>/import-media/', views.import_images_from_media, name='import_images_from_media'),
    path("media-browse/", views.media_browse, name="media_browse_root"),
    path("media-browse/<path:subpath>/", views.media_browse, name="media_browse"),
    path("media-browse/", views.media_browse, name="media_browse_root"),
    path("media-browse/<path:subpath>/", views.media_browse, name="media_browse"),
        # NEW: Import every image in a folder you’re currently browsing
    path(
        "media-browse-import/<int:project_pk>/<path:subpath>/",
        views.import_media_folder,
        name="import_media_folder",
    ),
        # NEW: folder import — root (no subpath)
    path(
        "media-browse-import/<int:project_pk>/",
        views.import_media_folder,
        name="import_media_folder_root",
    ),
    # NEW: folder import — inside folders (has subpath)
    path(
        "media-browse-import/<int:project_pk>/<path:subpath>/",
        views.import_media_folder,
        name="import_media_folder",
    ),
]

# Development-only media/static
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
