from django.urls import path
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.conf import settings
from django.conf.urls.static import static
from django.contrib.auth.decorators import login_required
from . import views

from . import views
from .views import HomeView, ProjectFromTemplateView, make_template, SignUpView
from .views import PatientDeleteView

app_name = "labeler"

urlpatterns = [
    # Home
    path("", HomeView.as_view(), name="home"),
    path("analytics/run/", login_required(views.run_analytics), name="run_analytics"),
    path("analytics/reset/", login_required(views.reset_auto_annotations), name="reset_auto_annotations"),
    path("nurse-intake/", login_required(views.nurse_intake), name="nurse_intake"),
    path("notifications/<int:pk>/read/", login_required(views.notification_mark_read), name="notification_mark_read"),
    path("notifications/<int:pk>/claim/", login_required(views.notification_claim_patient), name="notification_claim_patient"),

    # Authentication
    path("signup/", SignUpView.as_view(template_name="labeler/auth/signup.html"), name="signup"),
    path(
        "login/",
        auth_views.LoginView.as_view(
            template_name="labeler/auth/login.html",
            redirect_authenticated_user=True,
            #extra_context={"next": str(reverse_lazy("labeler:patient-list"))},
        ),
        name="login",
    ),
    # path(
    #     "logout/",
    #     auth_views.LogoutView.as_view(
    #         template_name="labeler/auth/logout.html",
    #         next_page=None,  # show confirmation page
    #         http_method_names=["get", "post"],
    #     ),
    #     name="logout",
    # ),
    path(
    "logout/",
    auth_views.LogoutView.as_view(next_page="login"),  # redirect to login
    name="logout",
    ),

    # Projects
    path("projects/", login_required(views.ProjectListView.as_view()), name="project_list"),
    path("project/create/", login_required(views.ProjectCreateView.as_view()), name="project_create"),
    path("project/<int:pk>/", login_required(views.ProjectDetailView.as_view()), name="project_detail"),
    path("project/<int:pk>/update/", login_required(views.ProjectUpdateView.as_view()), name="project_update"),
    path("project/<int:pk>/delete/", login_required(views.ProjectDeleteView.as_view()), name="project_delete"),
    path("project/<int:pk>/send/", login_required(views.send_project_to_doctor), name="project_send"),

    # Create from template & toggle template flag
    path("projects/new/from/<int:template_pk>/", login_required(ProjectFromTemplateView.as_view()), name="project_from_template"),
    path("projects/<int:pk>/template-toggle/", login_required(make_template), name="make_template"),

    # (Optional legacy aliases if you still link to them)
    path("project/create-from-template/", login_required(ProjectFromTemplateView.as_view()), name="project_from_template_legacy1"),
    path("projects/create-from-template/", login_required(ProjectFromTemplateView.as_view()), name="project_from_template_legacy2"),
    path("projects/create-from-template/<int:template_pk>/", login_required(ProjectFromTemplateView.as_view()), name="project_from_template_legacy3"),

    # Images
    path("project/<int:project_pk>/upload-images/", login_required(views.image_upload), name="image_upload"),
    path("image/<int:pk>/", login_required(views.ImageDetailView.as_view()), name="image_detail"),
    path("image/<int:pk>/delete/", login_required(views.delete_image), name="delete_image"),

    # Annotations
    path("image/<int:image_pk>/save-annotations/", login_required(views.save_annotations), name="save_annotations"),
    path("image/<int:image_pk>/auto-detect/", login_required(views.auto_detect), name="auto_detect"),
    path("images/<int:image_pk>/compare/", login_required(views.compare_annotations_view), name="compare_annotations"),

    # Labels
    path("project/<int:project_pk>/label/create/", login_required(views.LabelCreateView.as_view()), name="label_create"),
    path("label/<int:pk>/update/", login_required(views.LabelUpdateView.as_view()), name="label_update"),
    path("label/<int:pk>/delete/", login_required(views.LabelDeleteView.as_view()), name="label_delete"),

    # Small API helpers
    path("api/image/<int:pk>/dimensions/", login_required(views.get_image_dimensions), name="image_dimensions"),

    # Model uploads (file + large-file AJAX + import from URL)
    path("projects/<int:pk>/upload-model/", login_required(views.upload_model), name="upload_model"),
    path("projects/<int:pk>/upload-large-model/", login_required(views.upload_large_model), name="upload_large_model"),
    path("projects/<int:pk>/upload-model-from-url/", login_required(views.upload_model_from_url), name="upload_model_from_url"),

    # Import images from /media URLs (pasted list)
    path("project/<int:project_pk>/import-media/", login_required(views.import_images_from_media), name="import_images_from_media"),
    path("media-browse/build-projects/", login_required(views.build_projects_bulk), name="build_projects_bulk"),
    path("media-browse/<path:subpath>/build-project/", login_required(views.build_project_for_folder), name="build_project_for_folder"),
    path("media-browse/<path:subpath>/build-projects/", login_required(views.build_projects_bulk), name="build_projects_bulk_in_sub"), 
    path("media-browse/<path:subpath>/delete/", login_required(views.delete_media_folder), name="delete_media_folder"),
    path("media-browse/<path:subpath>/download/", login_required(views.download_media_folder), name="download_media_folder"),
    # Media browser (root + nested) with optional ?project=<id>
    path("media-browse/", login_required(views.media_browse), name="media_browse_root"),
    path("media-browse/<path:subpath>/", login_required(views.media_browse), name="media_browse"),

    # Folder import endpoints (root and with subpath)
    path("media-browse-import/<int:project_pk>/", login_required(views.import_media_folder), name="import_media_folder_root"),
    path("media-browse-import/<int:project_pk>/<path:subpath>/", login_required(views.import_media_folder), name="import_media_folder"),

    # Exports
    path("projects/<int:project_id>/export/yolov5/", views.export_project_yolov5, name="export_project_yolov5"),

    path("projects/<int:pk>/attach-existing-model/",login_required(views.attach_existing_model),name="attach_existing_model"),

 # add near other routes
    path("patients/", login_required(views.PatientListView.as_view()), name="patient-list"),
    path("patient/create/", login_required(views.ProjectCreateView.as_view()), name="patient-create"),
    path("patient/<int:pk>/", login_required(views.ProjectDetailView.as_view()), name="patient-detail"),
    path("patient/<int:pk>/update/", login_required(views.ProjectUpdateView.as_view()), name="patient-update"),
  #  path("patient/<int:pk>/delete/", login_required(views.ProjectDeleteView.as_view()), name="patient-delete"),
 

    # urls.py
    #path("patients/", views.PatientListView.as_view(), name="patient-list"),
    path("patients/<int:pk>/hide/", views.patient_hide, name="patient-hide"),
    path("patients/<int:pk>/unhide/", views.patient_unhide, name="patient-unhide"),
    path("patients/", views.patient_list, name="patient-list"),
   # path("patient/<int:pk>/delete/", PatientDeleteView.as_view(), name="patient-delete"),
    path("patient/<int:pk>/delete/", PatientDeleteView.as_view(), name="patient-delete"),
    
]

# Serve media/static in DEBUG only
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
