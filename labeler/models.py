import os
from pathlib import Path
from PIL import Image as PILImage
from django.core.exceptions import ValidationError
from django.core.validators import FileExtensionValidator
from django.db import models
from django.urls import reverse
from django.utils.text import slugify
from django.contrib.auth.models import User
from pathlib import Path
from django.conf import settings

def validate_image_extension(value):
    if os.path.splitext(value.name)[1].lower() not in (
        ".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp"
    ):
        raise ValidationError("Unsupported file extension.")

def get_upload_path(instance, filename):
    return os.path.join(
        "projects",
        slugify(instance.project.name),
        "images",
        filename,
    )

def get_model_upload_path(instance, filename):
    return f"projects/{instance.id}/models/{filename}"

class Project(models.Model):

    name = models.CharField(
        max_length=200,
        help_text="Name of the project (must be unique per user)"
    )
    description = models.TextField(
        blank=True,
        null=True,
        help_text="Description of the project"
    )
    onnx_model = models.FileField(
        upload_to=get_model_upload_path,
        blank=True,
        null=True,
        validators=[FileExtensionValidator(allowed_extensions=['onnx'])],
        help_text="Upload ONNX model for automatic detection"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    is_template = models.BooleanField(
        default=False,
        help_text="If checked, this project acts as a template"
    )
    owner = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='projects',
        #editable=False
    )

    class Meta:
        ordering = ["-created_at"]
        unique_together = ('name', 'owner')
        verbose_name = "Project"
        verbose_name_plural = "Projects"

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("labeler:project_detail", kwargs={"pk": self.pk})

    def clean(self):
        # Prevent templates from having ONNX models
        if self.is_template and self.onnx_model:
            raise ValidationError("Template projects cannot have ONNX models")

    def save(self, *args, **kwargs):
        self.name = self.name.strip().title()
        self.full_clean()  # Run model validation before saving
        super().save(*args, **kwargs)

class Label(models.Model):
    project = models.ForeignKey(
        Project,
        related_name="labels",
        on_delete=models.CASCADE,
        help_text="Project this label belongs to"
    )
    name = models.CharField(
        max_length=100,
        help_text="Name of the label"
    )
    color = models.CharField(
        max_length=7,
        default="#FF0000",
        help_text="Color for the label in hex format"
    )
    description = models.TextField(
        blank=True,
        null=True,
        help_text="Description of the label"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("project", "name")
        ordering = ["name"]
        verbose_name = "Label"
        verbose_name_plural = "Labels"

    def __str__(self):
        return f"{self.name} ({self.project.name})"

    def save(self, *args, **kwargs):
        self.color = (self.color or "#FF0000").strip().upper()
        if not self.color.startswith("#"):
            self.color = "#" + self.color
        super().save(*args, **kwargs)

class Image(models.Model):
    project = models.ForeignKey(
        Project,
        related_name="images",
        on_delete=models.CASCADE,
        help_text="Project this image belongs to"
    )
    name = models.CharField(
        max_length=255,
        blank=True,
        help_text="Name of the image"
    )
    image = models.ImageField(
        upload_to=get_upload_path,
        validators=[validate_image_extension],
        help_text="Uploaded image file"
    )
    width = models.PositiveIntegerField(
        blank=True,
        null=True,
        help_text="Width of the image in pixels"
    )
    height = models.PositiveIntegerField(
        blank=True,
        null=True,
        help_text="Height of the image in pixels"
    )
    uploaded_at = models.DateTimeField(
        auto_now_add=True,
        help_text="When the image was uploaded"
    )
    is_annotated = models.BooleanField(
        default=False,
        help_text="Whether the image has annotations"
    )
    is_manually_labeled = models.BooleanField(
        default=False,
        help_text="Whether annotations were manually saved by user"
    )

    class Meta:
        ordering = ["-uploaded_at"]
        verbose_name = "Image"
        verbose_name_plural = "Images"

    def __str__(self):
        return self.name or os.path.basename(self.image.name)

    def get_absolute_url(self):
        return reverse("labeler:image_detail", kwargs={"pk": self.pk})

    def save(self, *args, **kwargs):
        if not self.name:
            self.name = Path(self.image.name).stem

        first_save = self._state.adding
        super().save(*args, **kwargs)

        if first_save and (not self.width or not self.height):
            try:
                with PILImage.open(self.image.path) as img:
                    self.width, self.height = img.size
                super().save(update_fields=["width", "height"])
            except Exception as e:
                print(f"Image dimension error: {e}")

    def update_annotation_status(self):
        self.is_annotated = self.annotations.exists()
        self.save(update_fields=["is_annotated"])

class Annotation(models.Model):
    image = models.ForeignKey(
        Image,
        related_name="annotations",
        on_delete=models.CASCADE,
        help_text="Image this annotation belongs to"
    )
    label = models.ForeignKey(
        Label,
        related_name="annotations",
        on_delete=models.CASCADE,
        help_text="Label for this annotation"
    )
    x = models.FloatField(help_text="X coordinate of bounding box")
    y = models.FloatField(help_text="Y coordinate of bounding box")
    width = models.FloatField(help_text="Width of bounding box")
    height = models.FloatField(help_text="Height of bounding box")
    confidence = models.FloatField(
        blank=True,
        null=True,
        help_text="Confidence score for automatic detections"
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        help_text="When the annotation was created"
    )
    is_manual = models.BooleanField(
        default=False,
        help_text="Whether annotation was created manually"
    )

    class Meta:
        ordering = ["id"]
        verbose_name = "Annotation"
        verbose_name_plural = "Annotations"

    def __str__(self):
        return f"{self.label.name} on {self.image.name}"

    def save(self, *args, **kwargs):
        # Set manual flag if not set and not from auto-detection
        if not self.pk and self.confidence is None:
            self.is_manual = True
        super().save(*args, **kwargs)
        
        # Update parent image's manual labeling status if needed
        if self.is_manual and not self.image.is_manually_labeled:
            self.image.is_manually_labeled = True
            self.image.save(update_fields=["is_manually_labeled"])

class AttachExistingModelForm(forms.Form):
    existing_model = forms.ChoiceField(
        choices=[], required=True,
        widget=forms.Select(attrs={"class": "form-select"})
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        base = Path(settings.MEDIA_ROOT) / "models"
        choices = []
        if base.exists():
            for p in sorted(base.rglob("*.onnx")):
                rel = p.relative_to(settings.MEDIA_ROOT).as_posix()  # e.g. models/det_large.onnx
                choices.append((rel, rel))
        self.fields["existing_model"].choices = choices
        