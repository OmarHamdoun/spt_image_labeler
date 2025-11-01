from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin
from django.urls import reverse, path
from django.utils.html import format_html
from django.http import HttpResponse, Http404
from django.core.files.storage import default_storage
from django import forms
from django.core.exceptions import PermissionDenied, ValidationError
from django.forms.widgets import ClearableFileInput
from django.contrib.auth import get_user_model
from django.utils.text import slugify
from PIL import Image as PILImage
import tempfile, zipfile, yaml, os

from .models import Project, Image, Annotation, Label

User = get_user_model()

# ---------- MULTI-FILE WIDGET & FIELD ----------
class MultiFileInput(ClearableFileInput):
    """Enable <input type=file multiple> in Django Admin."""
    allow_multiple_selected = True

class MultipleFileField(forms.FileField):
    """
    A FileField that accepts a list of files from a multi-file widget.
    Prevents 'No file was submitted' errors when multiple files are posted.
    """
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("widget", MultiFileInput(attrs={"multiple": True}))
        kwargs.setdefault("required", False)
        super().__init__(*args, **kwargs)

    def to_python(self, data):
        if not data:
            return []
        # Admin may pass a single file or a list/tuple
        if isinstance(data, (list, tuple)):
            return list(data)
        return [data]

    def validate(self, data):
        # If required and empty
        if self.required and not data:
            raise ValidationError(self.error_messages["required"], code="required")
        # Validate each file individually using base class logic
        for f in data:
            super().validate(f)

# ---------- FORMS & INLINES ----------
class LabelForm(forms.ModelForm):
    class Meta:
        model = Label
        fields = "__all__"
        widgets = {"color": forms.TextInput(attrs={"type": "color"})}

class ProjectAdminForm(forms.ModelForm):
    # Extra field exposed on the Project form for bulk-upload
    upload_images = MultipleFileField(label="Upload images (you can select multiple files)")

    class Meta:
        model = Project
        fields = "__all__"  # includes owner + our extra field

    # Optional: reject non-image files
    def clean_upload_images(self):
        files = super().clean_upload_images()  # already a list
        for f in files:
            ct = getattr(f, "content_type", "")
            if ct and not ct.startswith("image/"):
                raise ValidationError(f"Only images are allowed: {f.name}")
        return files
    def clean_upload_images(self):
        # value is already cleaned by MultipleFileField.to_python() -> list[UploadedFile]
        files = self.cleaned_data.get("upload_images") or []
        # Optional: basic validation
        for f in files:
            ct = getattr(f, "content_type", "")
            if ct and not ct.startswith("image/"):
                from django.core.exceptions import ValidationError
                raise ValidationError(f"Only images are allowed: {f.name}")
        return files

class LabelInline(admin.TabularInline):
    model = Label
    form = LabelForm
    extra = 1

class ImageInline(admin.TabularInline):
    model = Image
    extra = 0
    # If your model uses "file" instead of "image", change this line:
    fields = ("image", "name", "uploaded_at")
    readonly_fields = ("uploaded_at",)

# ---------- PROJECT ADMIN ----------
class ProjectAdmin(admin.ModelAdmin):
    form = ProjectAdminForm
    list_display = ("name", "owner", "created_at", "is_template", "export_yolov5_link")
    list_filter = ("owner", "is_template")
    search_fields = ("name", "owner__username")
    readonly_fields = ("created_at", "updated_at")
    inlines = [LabelInline, ImageInline]

    # Explicit fields so "upload_images" always renders (ensures multipart/form-data)
    fields = (
        "name",
        "owner",          # hidden/locked for non-admins in get_form
        "description",
        "onnx_model",
        "is_template",
        "upload_images",  # <-- multi-upload field
        "created_at",
        "updated_at",
    )

    # Show all to admins; only own projects to others
    def get_queryset(self, request):
        qs = super().get_queryset(request)
        return qs if request.user.is_superuser else qs.filter(owner=request.user)

    # Owner dropdown rules
    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == "owner":
            kwargs["queryset"] = (
                User.objects.all().order_by("username")
                if request.user.is_superuser
                else User.objects.filter(pk=request.user.pk)
            )
        return super().formfield_for_foreignkey(db_field, request, **kwargs)

    # Hide/lock owner for non-admins
    def get_form(self, request, obj=None, **kwargs):
        form = super().get_form(request, obj, **kwargs)
        if not request.user.is_superuser and "owner" in form.base_fields:
            if obj:
                form.base_fields["owner"].disabled = True
            else:
                form.base_fields["owner"].initial = request.user
                form.base_fields["owner"].widget = forms.HiddenInput()
        return form

    def save_model(self, request, obj, form, change):
        """
        Enforce owner for non-admins and create Image rows for all uploaded files.
        """
        if not request.user.is_superuser:
            obj.owner = request.user

        # Save project first to get a PK
        super().save_model(request, obj, form, change)

        # Use the FORM's cleaned list (works with multiple files)
        files = form.cleaned_data.get("upload_images") or []
        created = 0
        for f in files:
            # If your Image model uses "file" instead of "image", change image=f to file=f
            Image.objects.create(project=obj, name=f.name, image=f)
            created += 1
        if created:
            self.message_user(
                request,
                f"Uploaded {created} image(s). Tip: hold Ctrl/Shift to select multiple files."
            )

    # ---------- your existing export UI ----------
    def export_yolov5_link(self, obj):
        request = getattr(self, "_current_request", None)
        if not request or not self.has_export_permission(request, obj):
            return "Not authorized"
        return format_html(
            '<a class="button" href="{}" '
            'style="background-color:#4CAF50;color:white;padding:5px 10px;'
            'text-decoration:none;border-radius:3px;">Export YOLOv5 + Images</a>',
            reverse("admin:export_yolov5", args=[obj.id]),
        )
    export_yolov5_link.short_description = "Export"

    def has_export_permission(self, request, obj):
        return request.user.is_superuser or obj.owner == request.user

    def changelist_view(self, request, extra_context=None):
        self._current_request = request
        return super().changelist_view(request, extra_context=extra_context)

    def get_urls(self):
        urls = super().get_urls()
        custom = [
            path(
                "<path:object_id>/export-yolov5/",
                self.admin_site.admin_view(self.export_yolov5),
                name="export_yolov5",
            ),
        ]
        return custom + urls

    def export_yolov5(self, request, object_id):
        try:
            project = Project.all_objects.get(id=object_id)
        except Project.DoesNotExist:
            raise Http404("Project does not exist")
        if not self.has_export_permission(request, project):
            raise PermissionDenied

        # We'll hold the zip bytes here and return after temp cleanup
        zip_bytes = None

        with tempfile.TemporaryDirectory() as temp_dir:
            base_dir = os.path.join(temp_dir, f"yolov5_{slugify(project.name)}")
            os.makedirs(os.path.join(base_dir, "images"), exist_ok=True)
            os.makedirs(os.path.join(base_dir, "labels"), exist_ok=True)

            # dataset.yaml
            image_count = project.images.count()
            print(f"[export] project {project.pk} has {image_count} images")

            yaml_content = {
                "path": os.path.abspath(base_dir),
                "train": "images",
                "val": "images",
                "nc": project.labels.count(),
                "names": [l.name for l in project.labels.all().order_by("id")],
            }
            with open(os.path.join(base_dir, "dataset.yaml"), "w") as f:
                yaml.dump(yaml_content, f, sort_keys=False)

            # Copy images and write label txts
            for image in project.images.all():
                print(f"[export] copying {image.image.name}")
                try:
                    img_path = os.path.join(base_dir, "images", image.name)
                    os.makedirs(os.path.dirname(img_path), exist_ok=True)
                    if hasattr(image.image, "path"):
                        with open(image.image.path, "rb") as src, open(img_path, "wb") as dst:
                            dst.write(src.read())
                    else:
                        # IMPORTANT: close storage file explicitly
                        with default_storage.open(image.image.name, "rb") as src:
                            content = src.read()
                        with open(img_path, "wb") as dst:
                            dst.write(content)

                    label_path = os.path.join(base_dir, "labels", f"{os.path.splitext(image.name)[0]}.txt")
                    os.makedirs(os.path.dirname(label_path), exist_ok=True)
                    with PILImage.open(img_path) as img:
                        w, h = img.size
                    with open(label_path, "w") as f:
                        for ann in image.annotations.all():
                            xc = (ann.x + ann.width / 2) / w
                            yc = (ann.y + ann.height / 2) / h
                            ww = ann.width / w
                            hh = ann.height / h
                            f.write(f"{ann.label.id} {xc:.6f} {yc:.6f} {ww:.6f} {hh:.6f}\n")

                except Exception as e:
                    print(f"Error processing image {image.name}: {e}")
                    continue

            # --- Build the zip safely on Windows ---
            # Option A (mkstemp) – safest on Windows:
            fd, zip_path = tempfile.mkstemp(suffix=".zip")
            os.close(fd)  # close the OS handle immediately
            try:
                with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
                    for root, _, files in os.walk(base_dir):
                        for file in files:
                            fp = os.path.join(root, file)
                            # Use arcname relative to temp_dir so we keep "yolov5_<name>/" top folder in the zip
                            z.write(fp, os.path.relpath(fp, temp_dir))

                # Read bytes now; we’ll return after the tempdir is cleaned up
                with open(zip_path, "rb") as f:
                    zip_bytes = f.read()
            finally:
                # Remove the on-disk zip file (not inside TemporaryDirectory, so clean it too)
                try:
                    os.unlink(zip_path)
                except FileNotFoundError:
                    pass

        # Now the TemporaryDirectory has been cleaned up successfully; return the response
        resp = HttpResponse(zip_bytes, content_type="application/zip")
        resp["Content-Disposition"] = f'attachment; filename="yolov5_{slugify(project.name)}.zip"'
        return resp

# ---------- LABEL ADMIN ----------
class LabelAdmin(admin.ModelAdmin):
    form = LabelForm
    list_display = ("name", "color_preview", "project")
    list_filter = ("project",)
    search_fields = ("name",)

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        return qs if request.user.is_superuser else qs.filter(project__owner=request.user)

    def color_preview(self, obj):
        if obj.color:
            return format_html(
                '<div style="width:20px;height:20px;background:{};border:1px solid #ccc;"></div>',
                obj.color
            )
        return "-"
    color_preview.short_description = "Color"

# ---------- USER ADMIN (Pending approvals) ----------
try:
    admin.site.unregister(User)
except admin.sites.NotRegistered:
    pass

@admin.register(User)
class UserAdmin(DjangoUserAdmin):
    actions = ["activate_accounts", "deactivate_accounts"]
    list_display = DjangoUserAdmin.list_display + ("is_active",)
    list_filter = DjangoUserAdmin.list_filter + ("is_active",)

    @admin.action(description="Approve selected users")
    def activate_accounts(self, request, queryset):
        updated = queryset.update(is_active=True)
        self.message_user(request, f"Activated {updated} user(s).")

    @admin.action(description="Deactivate selected users")
    def deactivate_accounts(self, request, queryset):
        updated = queryset.update(is_active=False)
        self.message_user(request, f"Deactivated {updated} user(s).")

# ---------- REGISTER ----------
admin.site.register(Project, ProjectAdmin)
admin.site.register(Image)
admin.site.register(Annotation)
admin.site.register(Label, LabelAdmin)
