from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.core.validators import FileExtensionValidator
from django.forms import formset_factory
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from .models import Project, Label, Image, Annotation

User = get_user_model()
from pathlib import Path
from django.conf import settings

import magic

class ProjectForm(forms.ModelForm):
    class Meta:
        model = Project
        fields = ["name", "description"]
        widgets = {
            "name": forms.TextInput(attrs={
                "class": "form-control",
                "placeholder": "Project name"
            }),
            "description": forms.Textarea(attrs={
                "class": "form-control",
                "rows": 3,
                "placeholder": "Project description"
            }),
        }

    def clean_name(self):
        name = self.cleaned_data.get('name')
        if name and len(name) < 3:
            raise forms.ValidationError("Name must be at least 3 characters long")
        return name

class ModelUploadForm(forms.ModelForm):
    class Meta:
        model = Project
        fields = ['onnx_model']
        widgets = {
            'onnx_model': forms.ClearableFileInput(attrs={
                'class': 'form-control',
                'accept': '.onnx'
            })
        }

    def clean_onnx_model(self):
        onnx_model = self.cleaned_data.get('onnx_model')
        if onnx_model:
            # File extension validation
            if not onnx_model.name.lower().endswith('.onnx'):
                raise forms.ValidationError("Only ONNX files are allowed")

            # File size validation (500MB max)
            if onnx_model.size > 500 * 1024 * 1024:
                raise forms.ValidationError("File too large (max 50MB)")
            
            # Magic number validation if python-magic is installed
            try:
                file_magic = magic.from_buffer(onnx_model.read(1024))
                onnx_model.seek(0)
                if 'ONNX' not in file_magic:
                    raise forms.ValidationError("File doesn't appear to be a valid ONNX model")
            except ImportError:
                pass  # python-magic not installed
            except Exception as e:
                raise forms.ValidationError(f"Error validating file: {str(e)}")
            
        return onnx_model

class LabelForm(forms.ModelForm):
    class Meta:
        model = Label
        fields = ["name", "color"]
        widgets = {
            "name": forms.TextInput(attrs={
                "class": "form-control",
                "placeholder": "Label name"
            }),
            "color": forms.TextInput(attrs={
                "type": "color",
                "class": "form-control form-control-color"
            }),
        }

    def clean_name(self):
        name = self.cleaned_data.get('name')
        if name and len(name) < 2:
            raise forms.ValidationError("Name must be at least 2 characters long")
        return name

class MultipleFileInput(forms.ClearableFileInput):
    allow_multiple_selected = True

class MultipleFileField(forms.FileField):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("widget", MultipleFileInput())
        super().__init__(*args, **kwargs)

    def clean(self, data, initial=None):
        single = super().clean
        if isinstance(data, (list, tuple)):
            return [single(d, initial) for d in data]
        return single(data, initial)

class ImageUploadForm(forms.Form):
    images = MultipleFileField(
        required=True,
        widget=MultipleFileInput(attrs={
            "multiple": True,
            "accept": "image/*",
            "class": "form-control"
        }),
        help_text="Select one or more images",
        validators=[FileExtensionValidator(
            allowed_extensions=["jpg", "jpeg", "png", "gif", "bmp", "webp"]
        )],
    )

class AnnotationForm(forms.ModelForm):
    class Meta:
        model = Annotation
        fields = ["label", "x", "y", "width", "height"]
        widgets = {
            "label": forms.Select(attrs={"class": "form-select"}),
            "x": forms.HiddenInput(),
            "y": forms.HiddenInput(),
            "width": forms.HiddenInput(),
            "height": forms.HiddenInput(),
        }

class BulkAnnotationForm(forms.Form):
    label = forms.ModelChoiceField(
        queryset=Label.objects.none(),
        widget=forms.Select(attrs={"class": "form-select"})
    )

    def __init__(self, *args, **kwargs):
        project = kwargs.pop("project", None)
        super().__init__(*args, **kwargs)
        if project:
            self.fields["label"].queryset = Label.objects.filter(project=project)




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


class NurseIntakeForm(forms.Form):
    PATIENT_PHOTO_HELP = "Capture a photo or upload an existing image (optional)"

    patient_name = forms.CharField(
        label="Patient Name",
        max_length=200,
        widget=forms.TextInput(attrs={
            "class": "form-control",
            "placeholder": "Jane Doe",
            "required": True,
        }),
    )
    patient_id = forms.CharField(
        label="Patient ID",
        max_length=50,
        required=False,
        widget=forms.TextInput(attrs={
            "class": "form-control",
            "placeholder": "Optional medical record ID",
        }),
    )
    age = forms.IntegerField(
        label="Age",
        required=False,
        min_value=0,
        widget=forms.NumberInput(attrs={
            "class": "form-control",
            "placeholder": "Age",
        }),
    )
    allergy_type = forms.CharField(
        label="Allergy Test Type",
        max_length=120,
        required=False,
        widget=forms.TextInput(attrs={
            "class": "form-control",
            "placeholder": "e.g. Skin prick test",
        }),
    )
    visit_notes = forms.CharField(
        label="Visit Notes",
        required=False,
        widget=forms.Textarea(attrs={
            "class": "form-control",
            "rows": 3,
            "placeholder": "Any additional notes for the allergist or detector team",
        }),
    )
    clinic_name = forms.CharField(
        label="Clinic Name",
        max_length=120,
        required=False,
        widget=forms.TextInput(attrs={
            "class": "form-control",
            "placeholder": "Clinic or department handling the visit",
        }),
    )
    photo_upload = MultipleFileField(
        label="Patient Photo(s)",
        required=False,
        widget=MultipleFileInput(attrs={
            "class": "form-control",
            "accept": "image/*",
        }),
        help_text=PATIENT_PHOTO_HELP,
    )
    photo_data = forms.CharField(
        required=False,
        widget=forms.HiddenInput(),
    )

    def clean(self):
        cleaned = super().clean()
        photo_files = cleaned.get("photo_upload")
        photo_data = (cleaned.get("photo_data") or "").strip()

        if photo_files and photo_data:
            raise forms.ValidationError("Please either upload image files or capture a photo, not both.")

        return cleaned


class SendProjectForm(forms.Form):
    doctor = forms.ModelChoiceField(
        queryset=User.objects.none(),
        empty_label="Select doctor",
        widget=forms.Select(attrs={"class": "form-select form-select-sm"}),
        label="Doctor",
    )

    def __init__(self, *args, **kwargs):
        current_user = kwargs.pop("current_user", None)
        super().__init__(*args, **kwargs)

        doctor_groups = Group.objects.filter(name__in=["Doctor", "Detector"])
        if doctor_groups.exists():
            qs = User.objects.filter(groups__in=doctor_groups, is_active=True)
        else:
            qs = User.objects.filter(is_staff=True, is_active=True)
        if current_user:
            qs = qs.exclude(pk=current_user.pk)
        self.fields["doctor"].queryset = qs.distinct().order_by("first_name", "last_name", "username")


class SignupForm(UserCreationForm):
    ROLE_CHOICES = (
        ("nurse", "Nurse"),
        ("detector", "Detector / Analyst"),
        ("viewer", "Viewer"),
    )

    role = forms.ChoiceField(
        choices=ROLE_CHOICES,
        widget=forms.Select(attrs={"class": "form-select"}),
        label="Role",
        help_text="This controls what parts of the app you can access after sign-up.",
    )

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("username", "email")

    def save(self, commit=True):
        user = super().save(commit=False)
        user.email = self.cleaned_data.get("email")
        role = self.cleaned_data.get("role")

        if role == "nurse":
            user.is_staff = False
        elif role == "detector":
            user.is_staff = True
        else:
            user.is_staff = False

        if commit:
            user.save()
            role_group, _ = Group.objects.get_or_create(name=role.capitalize())
            user.groups.add(role_group)
        return user
