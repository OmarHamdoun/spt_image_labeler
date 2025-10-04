from django import forms
from django.core.validators import FileExtensionValidator
from django.forms import formset_factory
from .models import Project, Label, Image, Annotation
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