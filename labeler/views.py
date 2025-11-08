# labeler/views.py

from __future__ import annotations

import base64
import json
import logging
import os
import re
import shutil
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode
from uuid import uuid4

import requests
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.models import Group
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied
from django.core.files import File
from django.core.files.base import ContentFile
from django.db import transaction
from django.forms import formset_factory
from django.http import (
    FileResponse,
    Http404,
    HttpResponse,
    HttpResponseNotFound,
    HttpResponseRedirect,
    HttpResponseServerError,
    JsonResponse,
)
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from django.views.generic import (
    CreateView,
    DeleteView,
    DetailView,
    ListView,
    TemplateView,
    UpdateView,
)

from .forms import ImageUploadForm, LabelForm, ModelUploadForm, ProjectForm, NurseIntakeForm, SignupForm, SendProjectForm
from .models import Annotation, Image, Label, Project, Patient, Notification
from .utils.inference import compare_annotations, run_rectangle_detection
# --- Add to views.py (near your existing media_browse/import code) ---
from django.views.decorators.http import require_POST
from django.db import IntegrityError
from django.core.exceptions import ValidationError
logger = logging.getLogger(__name__)
# at top of views.py (helpers if not already present)
from pathlib import Path
from datetime import datetime
from django.conf import settings
from django.urls import reverse
# top of views.py (imports)
from pathlib import Path
from django.conf import settings
from django.core.files import File
from django.utils.timezone import now
from django.utils.text import slugify
from django.utils.dateparse import parse_date

from .models import Project, Image, Label  # adjust if your names differ
from django.db.models import Count, Sum, Q, IntegerField, Case, When, F, Value
from django.db.models.functions import Coalesce
from datetime import timedelta, datetime
from django.views.generic import DeleteView
from django.urls import reverse_lazy
from django.utils import timezone
from datetime import timedelta, datetime
from .forms import AttachExistingModelForm
from .utils_hidden import get_hidden_ids, hide_id, unhide_id
from .utils_ignore import get_ignored_folders, ignore_folder
import logging
log = logging.getLogger(__name__)
DEFAULT_PIXELS_PER_MM = 98 / 25.4  # ≈3.86 px per mm
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".gif", ".webp"}

def _is_image_path(p: Path) -> bool:
    return p.is_file() and p.suffix.lower() in IMAGE_EXTS

def _folder_has_images(dir_path: Path) -> bool:
    try:
        for f in dir_path.iterdir():
            if _is_image_path(f):
                return True
    except Exception:
        pass
    return False

def _parse_patient_folder(name: str):
    s = name.rstrip("/").strip()
    i = s.rfind("_")
    if 0 < i < len(s)-1 and s[i+1:].isdigit():
        return s[:i].replace("_"," ").strip(), s[i+1:]
    return s.replace("_"," ").strip(), None


def _is_valid_patient_folder(name: str) -> bool:
    base = name.rstrip("/").strip()
    idx = base.rfind("_")
    return idx > 0 and base[idx+1:].isdigit()


def project_media_dirs(project):
    owner = project.owner
    owner_slug = slugify(getattr(owner, "username", "") or f"user-{owner.pk}")
    project_slug = slugify(project.name)
    dirs = [
        Path(settings.MEDIA_ROOT) / "projects" / owner_slug / project_slug,
    ]
    if project.pk:
        dirs.append(Path(settings.MEDIA_ROOT) / "projects" / str(project.pk))
    dirs.append(Path(settings.MEDIA_ROOT) / "projects" / project_slug)
    return dirs


def _patient_folder_name(patient_name: str, patient_id: str | None) -> str | None:
    patient_name = (patient_name or "").strip()
    patient_id = (patient_id or "").strip()
    if not patient_name or not patient_id:
        return None
    safe_name = re.sub(r"[^A-Za-z0-9]+", "_", patient_name).strip("_")
    safe_id = re.sub(r"[^0-9]+", "", patient_id)
    if not safe_name or not safe_id:
        return None
    return f"{safe_name}_{safe_id}"


def _copy_image_to_patient_folder(source_path: Path, patient_name: str, patient_id: str | None):
    folder_name = _patient_folder_name(patient_name, patient_id)
    if not folder_name:
        return
    target_dir = Path(settings.MEDIA_ROOT) / folder_name
    target_dir.mkdir(parents=True, exist_ok=True)
    target_path = target_dir / source_path.name
    if source_path.exists():
        try:
            shutil.copy2(source_path, target_path)
        except Exception:
            pass


def _patient_from_project_name(project_name: str):
    m = re.match(r"^(.*?)\s*\((\d+)\)", project_name or "")
    if m:
        return m.group(1).strip(), m.group(2).strip()
    return None, None


def _apply_date_range(qs, request):
    """
    Limit a queryset by optional ?date_from=YYYY-MM-DD and ?date_to=YYYY-MM-DD parameters.
    """
    date_from_str = request.GET.get("date_from") or ""
    date_to_str = request.GET.get("date_to") or ""

    date_from = parse_date(date_from_str)
    if date_from:
        qs = qs.filter(created_at__date__gte=date_from)

    date_to = parse_date(date_to_str)
    if date_to:
        qs = qs.filter(created_at__date__lte=date_to)

    return qs


def _build_patient_uuid(patient_name: str | None, patient_id: str | None, fallback: str | None = None):
    if patient_id:
        return patient_id.strip()
    if fallback:
        return fallback
    base = slugify(patient_name or "patient")
    return f"{base}-{uuid4().hex[:8]}"


def _unique_project_name(base_name: str, owner) -> str:
    final_name = base_name.strip()
    counter = 1
    qs = Project.all_objects.filter(is_active=True)
    while qs.filter(owner=owner, name__iexact=final_name).exists():
        final_name = f"{base_name} [{counter}]"
        counter += 1
    return final_name


def _clone_project_for_owner(project: Project, owner, *, force_new: bool = False):
    """
    Clone a project for the specified owner. By default we reuse an existing project
    that shares the patient_uuid/patient_id to avoid handing the same patient
    multiple times to the same doctor. When force_new=True we always create a new
    copy (used when explicitly claiming an intake notification).
    """
    if not force_new:
        patient_uuid = project.patient_uuid
        if patient_uuid:
            existing = Project.objects.filter(owner=owner, patient_uuid=patient_uuid, is_active=True).first()
            if existing:
                return existing
        else:
            patient_name, patient_id = _patient_from_project_name(project.name)
            if patient_id:
                existing = Project.objects.filter(owner=owner, name__icontains=f"({patient_id})").first()
                if existing:
                    return existing
    else:
        patient_uuid = project.patient_uuid

    with transaction.atomic():
        clone = Project.objects.create(
            owner=owner,
            name=_unique_project_name(project.name, owner),
            description=project.description,
            is_template=project.is_template,
            patient_uuid=patient_uuid or uuid4().hex,
        )

        label_map = {}
        for label in project.labels.all():
            new_label = Label.objects.create(
                project=clone,
                name=label.name,
                color=label.color,
            )
            label_map[label.pk] = new_label

        for image in project.images.all():
            new_image = Image(project=clone, name=image.name)
            base_filename = os.path.basename(image.image.name)
            if hasattr(image.image, "path"):
                with open(image.image.path, "rb") as src:
                    new_image.image.save(base_filename, File(src), save=True)
            else:
                with default_storage.open(image.image.name, "rb") as src:
                    new_image.image.save(base_filename, File(src), save=True)

            for ann in image.annotations.all():
                mapped_label = label_map.get(ann.label_id)
                if not mapped_label:
                    continue
                Annotation.objects.create(
                    image=new_image,
                    label=mapped_label,
                    x=ann.x,
                    y=ann.y,
                    width=ann.width,
                    height=ann.height,
                    confidence=ann.confidence,
                    is_manual=ann.is_manual,
                )

        if project.onnx_model:
            base_name = os.path.basename(project.onnx_model.name)
            if hasattr(project.onnx_model, "path"):
                with open(project.onnx_model.path, "rb") as src:
                    clone.onnx_model.save(base_name, File(src), save=True)
            else:
                with default_storage.open(project.onnx_model.name, "rb") as src:
                    clone.onnx_model.save(base_name, File(src), save=True)
        return clone

# ====================== Error Handlers ======================

def handler404(request, exception, template_name="errors/404.html"):
    try:
        return render(request, template_name, status=404)
    except Exception:
        return HttpResponseNotFound("Page not found.")

def handler500(request, template_name="errors/500.html"):
    try:
        return render(request, template_name, status=500)
    except Exception:
        return HttpResponseServerError("Internal server error.")

# ===================== Authentication Views =====================

class SignUpView(CreateView):
    form_class = SignupForm
    success_url = reverse_lazy('login')
    template_name = 'labeler/auth/signup.html'

    def form_valid(self, form):
        user = form.save()
        user.is_active = False
        user.save(update_fields=["is_active"])
        self.object = user

        messages.info(
            self.request,
            "Your account request has been submitted. An administrator will activate it soon."
        )

        return HttpResponseRedirect(self.get_success_url())

# ======================== Project Views ========================

LabelFormSet = formset_factory(LabelForm, extra=1, can_delete=True, min_num=1, validate_min=True)

class ProjectListView(LoginRequiredMixin, ListView):
    model = Project
    template_name = 'labeler/patient_list.html'
    context_object_name = 'projects'

    def get_queryset(self):
        user = self.request.user
        if user.is_superuser:
            base = Project.all_objects.active()
        else:
            base = Project.objects.filter(owner=user)

        qs = base.annotate(
            total_images=Count('images', distinct=True),
            labeled_images=Coalesce(
                Sum(
                    Case(
                        When(images__is_annotated=True, then=1),
                        default=0,
                        output_field=IntegerField(),
                    )
                ),
                Value(0),
                output_field=IntegerField(),
            ),
        ).annotate(
            unlabeled_images=F('total_images') - F('labeled_images'),
            label_pct=Case(
                When(total_images__gt=0, then=100 * F('labeled_images') / F('total_images')),
                default=Value(0),
                output_field=IntegerField(),
            ),
        ).order_by('-created_at')

        return qs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx['is_admin'] = self.request.user.is_superuser
        return ctx

class ProjectDetailView(LoginRequiredMixin, DetailView):
    model = Project
    template_name = 'labeler/project_detail.html'
    context_object_name = 'project'

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx['images'] = self.object.images.all()
        ctx['labels'] = self.object.labels.all()
        ctx['is_admin'] = self.request.user.is_superuser
        is_nurse = self.request.user.groups.filter(name__iexact="Nurse").exists()
        can_send = is_nurse or self.request.user.is_superuser
        ctx['can_send_project'] = can_send
        if can_send:
            ctx['send_form'] = SendProjectForm(current_user=self.request.user)
        return ctx

    def get_queryset(self):
        if self.request.user.is_superuser or self.request.user.is_staff:
            return Project.all_objects.all()
        return Project.objects.filter(owner=self.request.user)

class ProjectCreateView(LoginRequiredMixin, CreateView):
    model = Project
    form_class = ProjectForm
    template_name = 'labeler/project_create.html'
    success_url = reverse_lazy('labeler:home')

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        if self.request.method == "POST":
            ctx['label_formset'] = LabelFormSet(self.request.POST, prefix='labels')
        else:
            default_labels = [
                {"name": "Negative", "color": "#EF4444"},
                {"name": "Positive", "color": "#22C55E"},
            ]
            ctx['label_formset'] = LabelFormSet(prefix='labels', initial=default_labels)
        return ctx

    def form_valid(self, form):
        form.instance.owner = self.request.user
        ctx = self.get_context_data()
        label_formset = ctx['label_formset']

        if label_formset.is_valid():
            self.object = form.save()
            existing_labels = set(
                self.object.labels.values_list("name", flat=True)
            )
            seen = set()
            for lf in label_formset:
                if not lf.cleaned_data.get('DELETE', False) and lf.cleaned_data.get('name'):
                    name = (lf.cleaned_data['name'] or '').strip()
                    color = lf.cleaned_data.get('color')
                    if not name:
                        continue
                    if name in existing_labels or name in seen:
                        continue
                    Label.objects.create(
                        project=self.object,
                        name=name,
                        color=color
                    )
                    seen.add(name)
            messages.success(self.request, 'Project created successfully!')
            return super().form_valid(form)

        messages.error(self.request, 'There were errors in your label definitions.')
        return self.render_to_response(self.get_context_data(form=form))

class ProjectUpdateView(LoginRequiredMixin, UpdateView):
    model = Project
    form_class = ProjectForm
    template_name = 'labeler/project_form.html'

    def get_success_url(self):
        return reverse('labeler:project_detail', kwargs={'pk': self.object.pk})

    def form_valid(self, form):
        messages.success(self.request, 'Project updated successfully!')
        return super().form_valid(form)

    def get_queryset(self):
        if self.request.user.is_superuser:
            return Project.all_objects.all()
        return Project.objects.filter(owner=self.request.user)

class ProjectDeleteView(LoginRequiredMixin, DeleteView):
    model = Project
    template_name = 'labeler/project_confirm_delete.html'
    success_url = reverse_lazy('labeler:project_list')

    def delete(self, request, *args, **kwargs):
        self.object = self.get_object()
        project_name = str(self.object)
        print(f"[delete] request method: {request.method}")
        for media_dir in project_media_dirs(self.object):
            print(f"[delete] checking {media_dir}")
            if media_dir.exists():
                print(f"[delete] removing {media_dir}")
                shutil.rmtree(media_dir, ignore_errors=True)
        self.object.delete()
        messages.success(request, f'Project “{project_name}” deleted successfully.')
        return redirect(self.get_success_url())

    def get_queryset(self):
        if self.request.user.is_superuser:
            return Project.all_objects.all()
        return Project.objects.filter(owner=self.request.user)

@login_required
@require_POST
def make_template(request, pk):
    proj = get_object_or_404(Project, pk=pk) if request.user.is_superuser else get_object_or_404(Project, pk=pk, owner=request.user)

    if not proj.is_template and proj.onnx_model:
        messages.error(request, 'Cannot make a project with an ONNX model into a template. Please remove the model first.')
        return redirect('labeler:project_detail', pk=pk)

    proj.is_template = not proj.is_template
    proj.save(update_fields=['is_template'])
    state = "now a template" if proj.is_template else "removed from templates"
    messages.success(request, f'"{proj.name}" is {state}.')
    return redirect(request.GET.get('next') or 'labeler:project_list')

# ======================== Create From Template ========================

class ProjectFromTemplateView(LoginRequiredMixin, CreateView):
    model = Project
    form_class = ProjectForm
    template_name = 'labeler/project_from_template.html'

    def dispatch(self, request, *args, **kwargs):
        self.template_project = None
        template_pk = kwargs.get('template_pk')
        if template_pk is not None:
            self.template_project = get_object_or_404(Project, pk=template_pk, is_template=True)
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx['template_projects'] = Project.objects.filter(is_template=True)

        if self.template_project:
            PrefillFormset = formset_factory(LabelForm, extra=0)
            initial_labels = [
                {'name': lbl.name, 'color': lbl.color}
                for lbl in self.template_project.labels.all()
            ]
            ctx['label_formset'] = PrefillFormset(initial=initial_labels, prefix='labels')
            ctx['is_template_copy'] = True
            ctx['template_project'] = self.template_project
        return ctx

    def get_initial(self):
        initial = super().get_initial()
        if self.template_project:
            initial.update({
                'name': f'Copy of {self.template_project.name}',
                'description': self.template_project.description,
            })
        return initial

    def form_valid(self, form):
        form.instance.owner = self.request.user
        resp = super().form_valid(form)
        if self.template_project:
            for lbl in self.template_project.labels.all():
                Label.objects.create(
                    project=self.object,
                    name=lbl.name,
                    color=lbl.color
                )
        messages.success(self.request, f'Project "{self.object.name}" created from template.')
        return resp

# ======================== Image Views ========================

@login_required
def image_upload(request, project_pk):
    project = (get_object_or_404(Project, pk=project_pk)
               if request.user.is_superuser
               else get_object_or_404(Project, pk=project_pk, owner=request.user))

    if request.method == "POST":
        form = ImageUploadForm(request.POST, request.FILES)
        if form.is_valid():
            for fp in request.FILES.getlist("images"):
                # skip names starting with "depth"
                if fp.name.lower().startswith("depth"):
                    messages.warning(request, f"Skipped '{fp.name}' due to prefix rule.")
                    continue

                if project.images.filter(name=fp.name).exists():
                    messages.warning(request, f"Image '{fp.name}' already exists and was skipped.")
                    continue

                img = Image.objects.create(project=project, image=fp, name=fp.name)
                if project.onnx_model:
                    run_rectangle_detection(img)

            messages.success(request, "Images uploaded successfully!")
            return redirect("labeler:project_detail", pk=project.pk)
        messages.error(request, "Upload failed – check file types")
    else:
        form = ImageUploadForm()

    return render(request, "labeler/image_upload.html", {
        "project": project,
        "form": form,
        "is_admin": request.user.is_superuser
    })


class ImageDetailView(LoginRequiredMixin, DetailView):
    model = Image
    template_name = 'labeler/image_detail.html'
    context_object_name = 'image'

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        image = self.object

        ctx['detection_classes'] = [
            {"id": lb.id, "name": lb.name, "color": lb.color}
            for lb in image.project.labels.all()
        ]

        annotations = []
        for ann in image.annotations.all().select_related('label'):
            w = float(ann.width)
            h = float(ann.height)
            longest_px = max(w, h)
            size_mm = round(longest_px / DEFAULT_PIXELS_PER_MM, 1) if longest_px > 0 else None

            annotations.append({
                "label_id": ann.label.id,
                "label_name": ann.label.name,
                "x": float(ann.x), "y": float(ann.y),
                "width": w, "height": h,
                "color": ann.label.color, "is_manual": ann.is_manual,
                "confidence": ann.confidence,
                "size_mm": size_mm,  # computed, not stored
            })
        ctx['existing_annotations'] = json.dumps(annotations)

        if not image.width or not image.height:
            image.save()

        all_images = image.project.images.order_by('id')
        ids = list(all_images.values_list('id', flat=True))
        idx = ids.index(image.id)
        ctx['prev_image'] = all_images[idx - 1] if idx > 0 else None
        ctx['next_image'] = all_images[idx + 1] if idx < len(ids) - 1 else None
        ctx['is_admin'] = self.request.user.is_superuser

        if image.annotations.filter(is_manual=True).exists() and image.annotations.filter(is_manual=False).exists():
            ctx['comparison_results'] = compare_annotations(image)
        return ctx

    def get_queryset(self):
        return Image.objects.all() if self.request.user.is_superuser else Image.objects.filter(project__owner=self.request.user)

@login_required
def delete_image(request, pk):
    image = (get_object_or_404(Image, pk=pk)
             if request.user.is_superuser
             else get_object_or_404(Image, pk=pk, project__owner=request.user))
    project_pk = image.project.pk
    if request.method == 'POST':
        image.delete()
        messages.success(request, 'Image deleted successfully.')
    return redirect('labeler:project_detail', pk=project_pk)

@login_required
def get_image_dimensions(request, pk):
    image = (get_object_or_404(Image, pk=pk)
             if request.user.is_superuser
             else get_object_or_404(Image, pk=pk, project__owner=request.user))
    return JsonResponse({
        "status": "success",
        "width": image.width,
        "height": image.height,
    })

# ===================== Annotation Views =====================
@csrf_exempt
@login_required
def save_annotations(request, image_pk):
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'Only POST requests are allowed'}, status=405)

    image = (get_object_or_404(Image, pk=image_pk)
             if request.user.is_superuser
             else get_object_or_404(Image, pk=image_pk, project__owner=request.user))

    try:
        data = json.loads(request.body or "{}")
        payload = data.get('annotations', []) or []

        # only allow labels that belong to this project
        valid_label_ids = set(Label.objects.filter(project=image.project).values_list('id', flat=True))

        with transaction.atomic():
            # Replace-on-save: drop ALL existing annotations (auto + manual)
            Annotation.objects.filter(image=image).delete()

            created = 0
            for ann in payload:
                try:
                    label_id = int(ann.get('label_id'))
                    if label_id not in valid_label_ids:
                        continue
                    Annotation.objects.create(
                        image=image,
                        label_id=label_id,
                        x=float(ann.get('x', 0)),
                        y=float(ann.get('y', 0)),
                        width=float(ann.get('width', 0)),
                        height=float(ann.get('height', 0)),
                        is_manual=True,   # user-confirmed result
                        confidence=None,  # optional: clear confidence on manual save
                    )
                    created += 1
                except (TypeError, ValueError):
                    continue

            # reflect status flags
            image.is_manually_labeled = created > 0
            image.update_annotation_status()  # typically sets is_annotated = image.annotations.exists()

        return JsonResponse({
            'status': 'success',
            'message': f'Saved {created} annotation(s)',
            'saved_count': created
        })
    except Exception as e:
        return JsonResponse({'status': 'error', 'message': f'Error saving annotations: {e}'}, status=400)

@csrf_exempt
@login_required
def auto_detect(request, image_pk):
    if request.method != "POST":
        return JsonResponse({"error": "POST only"}, status=405)

    image = (get_object_or_404(Image, pk=image_pk)
             if request.user.is_superuser
             else get_object_or_404(Image, pk=image_pk, project__owner=request.user))

    # Remove any previous auto-detections
    image.annotations.filter(is_manual=False).delete()

    # Run detector (creates non-manual annotations)
    success, n, message = run_rectangle_detection(image)
    if not success:
        return JsonResponse({"status": "error", "message": message}, status=400)

    image.update_annotation_status()
    return JsonResponse({
        "status": "success",
        "created": n,
        "message": message or "Auto-detect ok",
        "is_manual": False
    })

@login_required
def compare_annotations_view(request, image_pk):
    image = (get_object_or_404(Image, pk=image_pk)
             if request.user.is_superuser
             else get_object_or_404(Image, pk=image_pk, project__owner=request.user))
    comparison_results = compare_annotations(image)
    return render(request, 'labeler/comparison_results.html', {
        'image': image,
        'results': comparison_results,
        'is_admin': request.user.is_superuser
    })

# ======================== Label Views ========================

class LabelCreateView(LoginRequiredMixin, CreateView):
    model = Label
    fields = ['name', 'color']
    template_name = 'labeler/label_form.html'

    def form_valid(self, form):
        project = (get_object_or_404(Project, pk=self.kwargs['project_pk'])
                   if self.request.user.is_superuser
                   else get_object_or_404(Project, pk=self.kwargs['project_pk'], owner=self.request.user))
        form.instance.project = project
        messages.success(self.request, 'Label created successfully!')
        return super().form_valid(form)

    def get_success_url(self):
        return reverse('labeler:project_detail', kwargs={'pk': self.object.project.pk})

class LabelUpdateView(LoginRequiredMixin, UpdateView):
    model = Label
    fields = ['name', 'color']
    template_name = 'labeler/label_form.html'

    def get_success_url(self):
        messages.success(self.request, 'Label updated successfully!')
        return reverse('labeler:project_detail', kwargs={'pk': self.object.project.pk})

    def get_queryset(self):
        return Label.objects.all() if self.request.user.is_superuser else Label.objects.filter(project__owner=self.request.user)

class LabelDeleteView(LoginRequiredMixin, DeleteView):
    model = Label
    template_name = 'labeler/label_confirm_delete.html'

    def get_success_url(self):
        messages.success(self.request, 'Label deleted successfully!')
        return reverse('labeler:project_detail', kwargs={'pk': self.object.project.pk})

    def get_queryset(self):
        return Label.objects.all() if self.request.user.is_superuser else Label.objects.filter(project__owner=self.request.user)

# ======================== Home View ========================

class HomeView(TemplateView):
    template_name = 'labeler/home.html'

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        if self.request.user.is_authenticated:
            is_admin = self.request.user.is_superuser
            patient_scope = Patient.objects.all() if is_admin else Patient.objects.filter(owner=self.request.user)
            image_qs = Image.objects.filter(project__in=patient_scope)
            is_nurse = self.request.user.groups.filter(name__iexact="Nurse").exists()

            if self.request.user.is_superuser:
                ctx['projects'] = Project.objects.all().order_by('-created_at')[:5]
                ctx['total_projects'] = Project.objects.count()
            else:
                ctx['projects'] = Project.objects.filter(owner=self.request.user).order_by('-created_at')[:5]
                ctx['total_projects'] = Project.objects.filter(owner=self.request.user).count()
            ctx['is_admin'] = is_admin
            ctx['stats'] = {
                "patients": patient_scope.count(),
                "images": image_qs.count(),
                "labeled": image_qs.filter(is_annotated=True).count(),
                "positive": patient_scope.filter(
                    images__annotations__label__name__iexact="Positive"
                ).distinct().count(),
            }
            ctx['notifications'] = self.request.user.notifications.filter(is_read=False).select_related("project")
            ctx['is_nurse'] = is_nurse
            recent = list(
                patient_scope.annotate(
                    total_images=Count('images', distinct=True),
                    labeled_images=Count(
                        'images',
                        filter=Q(images__is_annotated=True),
                        distinct=True,
                    ),
                    positive_hits=Count(
                        'images__annotations',
                        filter=Q(images__annotations__label__name__iexact="Positive"),
                        distinct=True,
                    ),
                ).order_by('-created_at')[:5]
            )
            for pat in recent:
                raw_name = pat.name or ""
                pat.display_name = raw_name.split("—", 1)[0].strip() or raw_name
                pat.has_positive = pat.positive_hits > 0
            ctx['recent_patients'] = recent
        else:
            ctx['projects'] = []
            ctx['total_projects'] = 0
            ctx['stats'] = {"patients": 0, "images": 0, "labeled": 0}
            ctx['recent_patients'] = []
            ctx['notifications'] = []
            ctx['is_nurse'] = False
        return ctx


@login_required
@require_POST
def run_analytics(request):
    user = request.user
    if user.is_superuser:
        images = Image.objects.select_related("project").all()
    else:
        images = Image.objects.select_related("project").filter(project__owner=user)

    total = images.count()
    processed = created_total = skipped_no_model = errors = 0

    for image in images.iterator():
        project = image.project
        if not project or not getattr(project, "onnx_model", None):
            skipped_no_model += 1
            continue

        processed += 1
        try:
            image.annotations.filter(is_manual=False).delete()
            success, created, _ = run_rectangle_detection(image)
            if success:
                created_total += created
                image.refresh_from_db(fields=["is_annotated", "is_manually_labeled"])
            else:
                errors += 1
        except Exception:
            errors += 1

    messages.info(
        request,
        (
            "Analytics completed. "
            f"Images scanned: {processed}/{total}, "
            f"annotations created: {created_total}, "
            f"skipped (no model): {skipped_no_model}, "
            f"errors: {errors}."
        ),
    )
    return redirect("labeler:home")


@login_required
@require_POST
def reset_auto_annotations(request):
    user = request.user
    if user.is_superuser:
        images = Image.objects.select_related("project").all()
    else:
        images = Image.objects.select_related("project").filter(project__owner=user)

    total = images.count()
    cleared = 0

    for image in images.iterator():
        deleted_count, _ = image.annotations.filter(is_manual=False).delete()
        if deleted_count:
            cleared += deleted_count

        has_manual = image.annotations.filter(is_manual=True).exists()
        image.is_annotated = has_manual
        image.is_manually_labeled = has_manual
        image.save(update_fields=["is_annotated", "is_manually_labeled"])

    messages.info(
        request,
        f"Cleared {cleared} auto annotations across {total} images."
    )
    return redirect("labeler:home")


@login_required
def nurse_intake(request):
    if not request.user.groups.filter(name__iexact="Nurse").exists():
        messages.error(request, "You do not have permission to access the patient intake dashboard.")
        return redirect("labeler:home")
    if request.method == "POST":
        form = NurseIntakeForm(request.POST, request.FILES)
        if form.is_valid():
            data = form.cleaned_data
            patient_name = data["patient_name"].strip()
            patient_id = (data.get("patient_id") or "").strip()
            age = data.get("age")
            allergy_type = (data.get("allergy_type") or "").strip()
            notes = (data.get("visit_notes") or "").strip()
            clinic_name = (data.get("clinic_name") or "").strip()

            display_name = patient_name
            if patient_id:
                display_name = f"{patient_name} ({patient_id})"

            timestamp = timezone.now().strftime("%Y-%m-%d")
            project_name = f"{display_name} — {timestamp}"

            description_lines = [
                f"Patient Name: {patient_name}",
                f"Patient ID: {patient_id or 'N/A'}",
                f"Age: {age if age is not None else 'N/A'}",
                f"Allergy Test: {allergy_type or 'N/A'}",
                f"Clinic: {clinic_name or 'N/A'}",
                f"Recorded by: {request.user.get_full_name() or request.user.username}",
                f"Recorded on: {timezone.now().strftime('%Y-%m-%d %H:%M')}",
            ]
            if notes:
                description_lines.append("")
                description_lines.append(notes)

            patient_uuid_value = _build_patient_uuid(patient_name, patient_id)

            project = Project.objects.create(
                owner=request.user,
                name=_unique_project_name(project_name, request.user),
                description="\n".join(description_lines),
                patient_uuid=patient_uuid_value,
            )
            _attach_default_onnx_from_settings(project)

            if project.labels.count() == 0:
                Label.objects.create(project=project, name="Negative", color="#EF4444")
                Label.objects.create(project=project, name="Positive", color="#22C55E")

            photo_files = data.get("photo_upload") or []
            raw_photo_data = (data.get("photo_data") or "").strip()
            photo_data = []
            if raw_photo_data:
                try:
                    photo_data = json.loads(raw_photo_data)
                    if not isinstance(photo_data, list):
                        photo_data = [raw_photo_data]
                except json.JSONDecodeError:
                    photo_data = [raw_photo_data]
            created_images = 0

            for entry in photo_data:
                try:
                    header, encoded = entry.split(",", 1)
                    ext = header.split("/")[-1].split(";")[0]
                    file_name = f"{slugify(display_name)}-intake-{created_images+1}.{ext or 'png'}"
                    photo_content = ContentFile(base64.b64decode(encoded), name=file_name)
                    image = Image(project=project, name=file_name)
                    image.image.save(file_name, photo_content, save=True)
                    created_images += 1
                except Exception:
                    continue

            for upload in photo_files:
                image = Image(project=project, name=upload.name)
                image.image.save(upload.name, upload, save=True)
                created_images += 1

            doctor_group = Group.objects.filter(name__in=["Doctor", "Detector"])
            if doctor_group.exists():
                recipients = get_user_model().objects.filter(groups__in=doctor_group).exclude(pk=request.user.pk).distinct()
            else:
                recipients = get_user_model().objects.filter(is_staff=True, is_active=True).exclude(pk=request.user.pk)

            Notification.objects.bulk_create([
                Notification(
                    user=doctor,
                    project=project,
                    message=f"New patient '{project_name}' is ready for review.",
                )
                for doctor in recipients
            ])

            messages.success(
                request,
                f"Patient '{project_name}' captured successfully ({created_images} image(s) saved)."
            )
            return redirect("labeler:patient-detail", pk=project.pk)
    else:
        form = NurseIntakeForm()

    return render(request, "labeler/nurse_intake.html", {
        "form": form,
    })


@login_required
@require_POST
def notification_mark_read(request, pk):
    notification = get_object_or_404(Notification, pk=pk, user=request.user)
    notification.is_read = True
    notification.save(update_fields=["is_read"])
    next_url = request.POST.get("next") or request.META.get("HTTP_REFERER") or reverse("labeler:home")
    return redirect(next_url)


@login_required
@require_POST
def notification_claim_patient(request, pk):
    notification = get_object_or_404(Notification, pk=pk, user=request.user)
    project = notification.project

    print(f"[assign] doctor={request.user} requesting project={project.pk} {project.name}")
    new_project = _clone_project_for_owner(project, request.user, force_new=True)
    print(f"[assign] deliver project {new_project.pk} to {request.user}")

    notification.is_read = True
    notification.save(update_fields=["is_read"])

    messages.success(request, f"You now have a copy of '{project.name}'.")
    return redirect("labeler:patient-detail", pk=new_project.pk)


@login_required
@require_POST
def send_project_to_doctor(request, pk):
    project = get_object_or_404(Project, pk=pk)

    is_nurse = request.user.groups.filter(name__iexact="Nurse").exists()
    if not (request.user.is_superuser or is_nurse):
        raise PermissionDenied("Only nurses may send projects to doctors.")
    if not request.user.is_superuser and project.owner != request.user:
        raise PermissionDenied("You can only send projects you created.")

    form = SendProjectForm(request.POST, current_user=request.user)
    if not form.is_valid():
        messages.error(request, "Please select a doctor before sending.")
        return redirect("labeler:project_detail", pk=project.pk)

    doctor = form.cleaned_data["doctor"]
    new_project = _clone_project_for_owner(project, doctor, force_new=True)

    Notification.objects.create(
        user=doctor,
        project=new_project,
        message=f"{request.user.get_full_name() or request.user.username} sent you '{project.name}'.",
    )

    messages.success(
        request,
        f"Sent '{project.name}' to {doctor.get_full_name() or doctor.username}."
    )
    return redirect("labeler:project_detail", pk=project.pk)

# ===================== Model Upload Views =====================

class ModelUploadView(LoginRequiredMixin, UpdateView):
    model = Project
    form_class = ModelUploadForm
    template_name = 'labeler/model_upload.html'

    def form_valid(self, form):
        if self.object.onnx_model:
            self.object.onnx_model.delete(save=False)
        self.object = form.save()
        messages.success(self.request, 'Model uploaded successfully!')
        return super().form_valid(form)

    def get_success_url(self):
        return reverse('labeler:project_detail', kwargs={'pk': self.object.pk})

    def get_queryset(self):
        return Project.objects.all() if self.request.user.is_superuser else Project.objects.filter(owner=self.request.user)

@login_required
def upload_large_model(request, pk):
    project = (get_object_or_404(Project, pk=pk)
               if request.user.is_superuser
               else get_object_or_404(Project, pk=pk, owner=request.user))

    if request.method == 'POST' and request.FILES.get('onnx_model'):
        try:
            if project.onnx_model:
                project.onnx_model.delete(save=False)
            project.onnx_model = request.FILES['onnx_model']
            project.save()
            return JsonResponse({'status': 'success', 'message': 'Model uploaded successfully', 'file_size': project.onnx_model.size})
        except Exception as e:
            return JsonResponse({'status': 'error', 'message': str(e)}, status=500)
    return JsonResponse({'status': 'error', 'message': 'Invalid request'}, status=400)

@login_required
def upload_model(request, pk):
    project = (get_object_or_404(Project, pk=pk)
               if request.user.is_superuser
               else get_object_or_404(Project, pk=pk, owner=request.user))

    if request.method == 'POST':
        form = ModelUploadForm(request.POST, request.FILES)
        if form.is_valid():
            try:
                if project.onnx_model:
                    project.onnx_model.delete(save=False)
                project.onnx_model = request.FILES['onnx_model']
                project.save()
                messages.success(request, "Model uploaded successfully!")
                return redirect('labeler:project_detail', pk=project.pk)
            except Exception as e:
                messages.error(request, f"Error saving file: {e}")
        else:
            for field, errors in form.errors.items():
                for error in errors:
                    messages.error(request, f"{field}: {error}")
    else:
        form = ModelUploadForm()

    return render(request, 'labeler/model_upload.html', {
        "project": project, "form": form, "is_admin": request.user.is_superuser
    })

# ---- Import model from Google Drive / generic URL ----

def _extract_gdrive_file_id(url: str):
    pats = [
        r"drive\.google\.com/file/d/([^/]+)/",
        r"drive\.google\.com/open\?id=([^&]+)",
        r"drive\.google\.com/uc\?export=download&id=([^&]+)",
    ]
    for p in pats:
        m = re.search(p, url)
        if m:
            return m.group(1)
    return None

def _download_gdrive(session: requests.Session, file_id: str, out_fh):
    url = f"https://drive.google.com/uc?export=download&id={file_id}"
    r = session.get(url, stream=True, timeout=120)
    r.raise_for_status()
    if "text/html" in r.headers.get("Content-Type", "") and "confirm=" in r.text:
        m = re.search(r'confirm=([0-9A-Za-z_]+)', r.text)
        if m:
            token = m.group(1)
            r = session.get(f"{url}&confirm={token}", stream=True, timeout=120)
            r.raise_for_status()
    filename = "model.onnx"
    cd = r.headers.get("Content-Disposition", "")
    m = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^\";]+)"?', cd)
    if m:
        filename = m.group(1)
    total = 0
    for chunk in r.iter_content(chunk_size=1024 * 1024):
        if chunk:
            out_fh.write(chunk); total += len(chunk)
    return filename, total

def _download_generic(session: requests.Session, url: str, out_fh):
    r = session.get(url, stream=True, timeout=120)
    r.raise_for_status()
    filename = "model.onnx"
    cd = r.headers.get("Content-Disposition", "")
    m = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^\";]+)"?', cd)
    if m:
        filename = m.group(1)
    total = 0
    for chunk in r.iter_content(chunk_size=1024 * 1024):
        if chunk:
            out_fh.write(chunk); total += len(chunk)
    return filename, total

@login_required
@require_POST
def upload_model_from_url(request, pk):
    project = (get_object_or_404(Project, pk=pk)
               if request.user.is_superuser
               else get_object_or_404(Project, pk=pk, owner=request.user))
    url = request.POST.get("model_url", "").strip()
    if not url:
        messages.error(request, "Please provide a URL.")
        return redirect('labeler:project_detail', pk=project.pk)
    try:
        with requests.Session() as s, tempfile.NamedTemporaryFile(suffix=".onnx", delete=False) as tmp:
            if "drive.google.com" in url:
                file_id = _extract_gdrive_file_id(url)
                if not file_id:
                    messages.error(request, "Could not parse Google Drive link.")
                    return redirect('labeler:project_detail', pk=project.pk)
                filename, total = _download_gdrive(s, file_id, tmp)
            else:
                if "dropbox.com" in url and "dl=1" not in url:
                    url = url.replace("?dl=0", "?dl=1")
                filename, total = _download_generic(s, url, tmp)

        if project.onnx_model:
            project.onnx_model.delete(save=False)

        with open(tmp.name, "rb") as fh:
            if not filename.lower().endswith(".onnx"):
                filename += ".onnx"
            project.onnx_model.save(filename, File(fh), save=True)

        messages.success(request, f"Model imported successfully ({total//(1024*1024)} MB).")
        return redirect('labeler:project_detail', pk=project.pk)
    except Exception as e:
        logger.error("Import failed", exc_info=True)
        messages.error(request, f"Import failed: {e}")
        return redirect('labeler:project_detail', pk=project.pk)

# ====================== Export (YOLOv5) ======================

@staff_member_required
def export_project_yolov5(request, project_id):
    """
    Export project data in YOLOv5 format as a zip.
    """
    project = get_object_or_404(Project, id=project_id)
    try:
        with tempfile.TemporaryDirectory() as temp_dir:
            dataset_dir = os.path.join(temp_dir, 'dataset')
            images_dir = os.path.join(dataset_dir, 'images')
            labels_dir = os.path.join(dataset_dir, 'labels')
            os.makedirs(images_dir, exist_ok=True)
            os.makedirs(labels_dir, exist_ok=True)

            yaml = ["path: ../dataset", "train: images", "val: images", "names:"]
            for i, label in enumerate(project.labels.all()):
                yaml.append(f"  {i}: {label.name}")
            os.makedirs(dataset_dir, exist_ok=True)
            with open(os.path.join(dataset_dir, 'dataset.yaml'), 'w') as f:
                f.write("\n".join(yaml))

            for image in project.images.all():
                img_path = os.path.join(images_dir, image.name)
                with open(img_path, 'wb') as f:
                    f.write(image.image.read())

                label_path = os.path.join(labels_dir, os.path.splitext(image.name)[0] + '.txt')
                with open(label_path, 'w') as f:
                    for ann in image.annotations.filter(is_manual=True):
                        x_center = (ann.x + ann.width / 2) / image.width
                        y_center = (ann.y + ann.height / 2) / image.height
                        w = ann.width / image.width
                        h = ann.height / image.height
                        class_id = list(project.labels.all()).index(ann.label)
                        f.write(f"{class_id} {x_center:.6f} {y_center:.6f} {w:.6f} {h:.6f}\n")

            temp_zip = tempfile.NamedTemporaryFile(delete=False)
            with zipfile.ZipFile(temp_zip.name, 'w') as zipf:
                for root, _, files in os.walk(dataset_dir):
                    for file in files:
                        file_path = os.path.join(root, file)
                        arcname = os.path.relpath(file_path, temp_dir)
                        zipf.write(file_path, arcname)

            with open(temp_zip.name, 'rb') as f:
                resp = HttpResponse(f.read(), content_type='application/zip')
                resp['Content-Disposition'] = f'attachment; filename="yolov5_{project.name}.zip"'
                return resp

    except Exception as e:
        logger.error(f"Export failed: {e}", exc_info=True)
        messages.error(request, f"Export failed: {e}")
        return redirect('labeler:project_detail', pk=project_id)

# ===================== Import images from existing /media URLs =====================

@login_required
@require_POST
def import_images_from_media(request, project_pk):
    # Allow superuser to import any project; otherwise only own projects
    project = (get_object_or_404(Project, pk=project_pk)
               if request.user.is_superuser
               else get_object_or_404(Project, pk=project_pk, owner=request.user))

    urls_text = request.POST.get('media_urls', '').strip()
    if not urls_text:
        messages.error(request, "Please paste one or more /media URLs.")
        return redirect('labeler:project_detail', pk=project.pk)

    imported, skipped, missing, errors = 0, 0, 0, 0
    for line in urls_text.splitlines():
        url = line.strip()
        if not url:
            continue

        # Accept absolute or relative: http://host:port/media/... OR /media/...
        if url.startswith('http://') or url.startswith('https://'):
            idx = url.find(settings.MEDIA_URL)
            if idx == -1:
                errors += 1
                continue
            rel = url[idx + len(settings.MEDIA_URL):]
        else:
            if not url.startswith(settings.MEDIA_URL):
                errors += 1
                continue
            rel = url[len(settings.MEDIA_URL):]

        # Map to filesystem path
        fs_path = os.path.normpath(os.path.join(settings.MEDIA_ROOT, rel.replace('/', os.sep)))

        # Ensure the path stays under MEDIA_ROOT
        if not os.path.abspath(fs_path).startswith(os.path.abspath(settings.MEDIA_ROOT)):
            errors += 1
            continue

        if not os.path.isfile(fs_path):
            missing += 1
            continue

        name = os.path.basename(fs_path)
        if project.images.filter(name=name).exists():
            skipped += 1
            continue

        try:
            with open(fs_path, 'rb') as fh:
                django_file = File(fh)
                img = Image(project=project, name=name)
                img.image.save(name, django_file, save=True)
            imported += 1
        except Exception:
            errors += 1

    msg = f"Imported: {imported}"
    if skipped:  msg += f", skipped (exists): {skipped}"
    if missing:  msg += f", not found: {missing}"
    if errors:   msg += f", errors: {errors}"
    messages.info(request, msg)
    return redirect('labeler:project_detail', pk=project.pk)

# ===================== Media Browser + Folder Import =====================

ALLOWED_IMPORT_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp"}
IMAGE_EXTS = ALLOWED_IMPORT_EXTS  # for thumbnails

def _is_image_path(path: Path) -> bool:
    return path.suffix.lower() in IMAGE_EXTS


def _safe_media_path(subpath: str) -> Path:
    base = Path(settings.MEDIA_ROOT).resolve()
    target = (base / subpath).resolve()
    if base not in target.parents and base != target:
        raise Http404("Out of media root")
    return target

def _folder_has_images(dir_path: Path) -> bool:
    """Return True if the folder has at least one image file (non-recursive)."""
    try:
        for f in dir_path.iterdir():
            if f.is_file() and f.suffix.lower() in IMAGE_EXTS:
                return True
    except Exception:
        pass
    return False

@login_required
def media_browse(request, subpath: str = ""):
    """
    'Clinic Patients' browser.
    - Lists folders that contain at least one image (thumb collage + newest-date).
    - When inside a folder, also lists image files at that level.
    - Parses folder name as 'Patient Name_123456' -> patient_name + patient_id.
    - Preserves ?project=<id> through navigation.
    """
    p = _safe_media_path(subpath)
    if not p.exists():
        raise Http404("Not found")

    # If a file path was hit directly, stream it (and support ?download=1)
    if p.is_file():
        response = FileResponse(open(p, "rb"))
        if request.GET.get("download"):
            response["Content-Disposition"] = f'attachment; filename="{p.name}"'
        return response

    base       = Path(settings.MEDIA_ROOT).resolve()
    media_url  = settings.MEDIA_URL.rstrip("/") + "/"
    project_id = request.GET.get("project")

    # --- helpers (local to the view for drop-in) ---
    def _stat_to_dates(path_obj: Path):
        try:
            mtime = datetime.fromtimestamp(path_obj.stat().st_mtime)
            return mtime.isoformat(), mtime.strftime("%Y-%m-%d")
        except Exception:
            return None, ""

    def _newest_image_mtime(dir_path: Path):
        newest = None
        try:
            for f in dir_path.iterdir():
                if f.is_file() and _is_image_path(f):
                    t = f.stat().st_mtime
                    if newest is None or t > newest:
                        newest = t
        except Exception:
            pass
        return newest

    def _parse_patient_from_folder(folder_name: str):
        """
        Strict parsing: split on the LAST underscore.
        'Patient Name_123456' -> ('Patient Name', '123456')
        If last token isn't digits, treat everything as name.
        """
        base_name = folder_name.rstrip("/").strip()
        idx = base_name.rfind("_")
        if idx > 0 and idx < len(base_name) - 1:
            name = base_name[:idx].replace("_", " ").strip()
            pid  = base_name[idx+1:].strip()
            if re.fullmatch(r"\d{3,}", pid):
                return name, pid
        return base_name.replace("_", " ").strip(), None

    entries = []

    # ---------- FOLDERS (only those with images) ----------
    for child in sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
        if not child.is_dir():
            continue
        if not _folder_has_images(child):
            continue

        abs_child = child.resolve()
        rel_path  = str(abs_child.relative_to(base)).replace(os.sep, "/")

        # keep ?project=<id> while navigating
        href = request.path.rstrip("/") + "/" + child.name
        if project_id:
            href = f"{href}?{urlencode({'project': project_id})}"

        # Gather up to 4 thumbnails from inside the folder
        thumbs = []
        for f in sorted(child.iterdir(), key=lambda x: x.name.lower()):
            if f.is_file() and _is_image_path(f):
                thumbs.append(media_url + str(f.resolve().relative_to(base)).replace(os.sep, "/"))
                if len(thumbs) == 4:
                    break

        # Folder date: newest image inside (fallback to folder mtime)
        newest = _newest_image_mtime(child)
        if newest is not None:
            modified_iso = datetime.fromtimestamp(newest).isoformat()
            modified_human = datetime.fromtimestamp(newest).strftime("%Y-%m-%d")
        else:
            modified_iso, modified_human = _stat_to_dates(child)

        # Parse patient info from folder name
        patient_name, patient_id = _parse_patient_from_folder(child.name)

        entries.append({
            "name": child.name + "/",
            "is_dir": True,
            "href": href,
            "rel_subpath": rel_path,
            "thumb_urls": thumbs,
            "modified": modified_iso,
            "modified_human": modified_human,
            "patient_name": patient_name,
            "patient_id": patient_id,
        })

    # ---------- FILES (images in the current folder) ----------
    # When viewing a specific folder, also show the image files inside it.
    for child in sorted(p.iterdir(), key=lambda x: (x.is_dir(), x.name.lower())):
        if child.is_file() and _is_image_path(child):
            rel_path = str(child.resolve().relative_to(base)).replace(os.sep, "/")
            rel_url = media_url + rel_path
            download_href = reverse("labeler:media_browse", kwargs={"subpath": rel_path})
            modified_iso, modified_human = _stat_to_dates(child)
            entries.append({
                "name": child.name,
                "is_dir": False,
                "is_image": True,
                "href": rel_url,     # clicking opens image directly
                "rel_url": rel_url,  # used by import checkbox in template
                "download_href": download_href,
                "modified": modified_iso,
                "modified_human": modified_human,
            })

    # Up-one-level link
    parent_href = None
    if subpath:
        parent_base = request.path.rstrip("/").rsplit("/", 1)[0] or request.path.rstrip("/")
        parent_href = f"{parent_base}?{urlencode({'project': project_id})}" if project_id else parent_base

    return render(request, "labeler/media_browse.html", {
        "rel": str(Path(subpath)) if subpath else "",
        "entries": entries,
        "parent_href": parent_href,
        "project_id": project_id,
        "current_subpath": subpath,
        "current_path": request.get_full_path(),
        "page_title": "Clinic Patients",
    })


@login_required
@require_POST
def delete_media_folder(request, subpath: str):
    """
    Delete a folder under MEDIA_ROOT that appears in the media browser.
    Redirect back to the current listing (or its parent) afterwards.
    """
    project_id = request.POST.get("project")
    next_url = request.POST.get("next")

    # Compute a safe fallback redirect
    parent = Path(subpath).parent if subpath else Path()
    if not next_url:
        if subpath and str(parent) != ".":
            next_url = reverse("labeler:media_browse", kwargs={"subpath": str(parent)})
        else:
            next_url = reverse("labeler:media_browse_root")
        if project_id:
            separator = "&" if "?" in next_url else "?"
            next_url = f"{next_url}{separator}{urlencode({'project': project_id})}"

    if not subpath:
        messages.error(request, "Cannot delete the media root folder.")
        return redirect(next_url)

    folder = _safe_media_path(subpath)
    if not folder.exists() or not folder.is_dir():
        messages.error(request, "Folder not found.")
        return redirect(next_url)

    try:
        shutil.rmtree(folder)
        messages.success(request, f'Deleted folder "{folder.name}".')
    except Exception as exc:  # pragma: no cover - defensive
        messages.error(request, f"Failed to delete folder: {exc}")

    return redirect(next_url)


@login_required
def download_media_folder(request, subpath: str):
    """
    Create a ZIP archive for the requested folder and stream it to the browser.
    """
    folder = _safe_media_path(subpath)
    if not folder.exists() or not folder.is_dir():
        raise Http404("Folder not found")

    tmp_file = tempfile.NamedTemporaryFile(suffix=".zip", delete=False)
    tmp_path = Path(tmp_file.name)
    tmp_file.close()

    with zipfile.ZipFile(tmp_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for root, _, files in os.walk(folder):
            for filename in files:
                file_path = Path(root) / filename
                rel_path = file_path.relative_to(folder)
                zf.write(file_path, arcname=str(Path(folder.name) / rel_path))

    file_handle = open(tmp_path, "rb")

    class _CleanupWrapper:
        def __init__(self, fh, path):
            self._fh = fh
            self._path = path

        def __getattr__(self, item):
            return getattr(self._fh, item)

        def close(self):
            try:
                self._fh.close()
            finally:
                try:
                    os.unlink(self._path)
                except OSError:
                    pass

    wrapped = _CleanupWrapper(file_handle, tmp_path)
    return FileResponse(wrapped, as_attachment=True, filename=f"{folder.name}.zip")


from pathlib import Path
import os

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.views.decorators.http import require_POST

# assumes: Project model, ALLOWED_IMPORT_EXTS, _safe_media_path(), import_images_from_media()

@login_required
@require_POST
def import_media_folder(request, project_id: int, subpath: str = ""):
    """
    Import images from MEDIA_ROOT/<subpath> into the given project.
    Skips files whose basename starts with 'depth' (case-insensitive).
    Supports optional 'recursive' checkbox and 'next' redirect target.
    """
    project = get_object_or_404(Project, pk=project_id)

    # where to go after import
    next_url = request.POST.get("next") or request.GET.get("next")
    if not next_url:
        next_url = reverse("labeler:project_detail", args=[project.id])

    # resolve target folder under MEDIA_ROOT
    folder = _safe_media_path(subpath) if "._safe_media_path" in globals() else (Path(settings.MEDIA_ROOT) / subpath).resolve()
    if not folder.exists() or not folder.is_dir():
        raise Http404("Folder not found")

    recursive = bool(request.POST.get("recursive"))
    exts = {e.lower() for e in ALLOWED_IMPORT_EXTS}  # e.g. {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff"}

    # collect candidate files
    paths: list[Path] = []
    if recursive:
        for file in folder.rglob("*"):
            if not file.is_file():
                continue
            if file.suffix.lower() not in exts:
                continue
            if file.name.lower().startswith("depth"):
                continue
            paths.append(file)
    else:
        for file in folder.iterdir():
            if not file.is_file():
                continue
            if file.suffix.lower() not in exts:
                continue
            if file.name.lower().startswith("depth"):
                continue
            paths.append(file)

    if not paths:
        messages.warning(request, "No importable images found in the selected folder.")
        return redirect(next_url)

    # import
    paths = sorted({p.resolve() for p in paths}, key=lambda p: p.name.lower())
    stats = import_images_from_media(project, [str(p) for p in paths])

    imported = stats.get("imported", 0)
    skipped  = stats.get("skipped", 0)
    missing  = stats.get("missing", 0)
    errors   = stats.get("errors", 0)

    messages.info(
        request,
        f"Imported: {imported}, skipped(existing): {skipped}, not found: {missing}, errors: {errors}"
    )
    return redirect(next_url)

def _newest_image_mtime(dir_path: Path):
    newest = None
    try:
        for f in dir_path.iterdir():
            if f.is_file() and _is_image_path(f):
                t = f.stat().st_mtime
                if newest is None or t > newest:
                    newest = t
    except Exception:
        pass
    return newest

def _parse_patient_from_folder(folder_name: str):
    """
    Strict parsing: 'Patient Name_123456' (split on LAST underscore).
    Returns (patient_name, patient_id or None).
    """
    base_name = folder_name.rstrip("/").strip()
    idx = base_name.rfind("_")
    if idx > 0 and idx < len(base_name) - 1:
        name = base_name[:idx].replace("_", " ").strip()
        pid  = base_name[idx+1:].strip()
        if re.fullmatch(r"\d{3,}", pid):
            return name, pid
    return base_name.replace("_", " ").strip(), None

def _human_date_from_folder(dir_path: Path):
    """Return ('YYYY-MM-DD', iso_dt) from newest image mtime or folder mtime."""
    ts = _newest_image_mtime(dir_path)
    if ts is None:
        try:
            ts = dir_path.stat().st_mtime
        except Exception:
            return "", None
    dt = datetime.fromtimestamp(ts)
    return dt.strftime("%Y-%m-%d"), dt.isoformat()





def _attach_default_onnx_from_settings(project) -> bool:
    """
    Attach the file at settings.DEFAULT_ONNX_MODEL if the project has no ONNX yet.
    Returns True if attached.
    """
    p = getattr(settings, "DEFAULT_ONNX_MODEL", None)
    if not p:
        return False
    fs = Path(p)
    if not fs.is_file():
        return False
    # change "onnx_model" below if your FileField has a different name
    if getattr(project, "onnx_model", None) and project.onnx_model:
        return False
    with open(fs, "rb") as fh:
        project.onnx_model.save(fs.name, File(fh), save=True)
    return True


# attach default ONNX once, using settings.DEFAULT_ONNX_MODEL
def _attach_default_onnx_from_settings(project) -> bool:
    p = getattr(settings, "DEFAULT_ONNX_MODEL", None)
    if not p:
        return False
    fs = Path(p)
    if not fs.is_file():
        return False
    # change "onnx_model" if your FileField name differs
    if getattr(project, "onnx_model", None) and project.onnx_model:
        return False
    with open(fs, "rb") as fh:
        project.onnx_model.save(fs.name, File(fh), save=True)
    return True


def _create_or_get_project_for_folder(request, dir_path: Path, rel_path_str: str):
    """
    Create project if missing; otherwise only add new images.
    Idempotent. Skips any image whose name starts with 'depth' (case-insensitive).
    Also attaches a default ONNX model if the project has none.
    """
    from .models import Project, Image, Label  # local import to avoid circulars

    base       = Path(settings.MEDIA_ROOT).resolve()
    owner      = request.user
    dir_path   = Path(dir_path)
    foldername = dir_path.name

    # Derive canonical project name using your existing helpers
    patient_name, patient_id = _parse_patient_from_folder(foldername)
    if not patient_id:
        raise ValueError(f"Folder '{foldername}' does not match required pattern <name>_<id>.")
    date_human, _            = _human_date_from_folder(dir_path)
    base_title = (patient_name if patient_id is None else f"{patient_name} ({patient_id})").strip()
    proj_name  = f"{base_title} — {date_human}".strip() if date_human else base_title
    patient_uuid_value = _build_patient_uuid(patient_name, patient_id, fallback=slugify(foldername))

    # Normalize helper (case-insensitive lookup for existing project by same owner+name)
    def _find_existing(name: str):
        qs = Project.objects.filter(owner=owner, is_active=True)
        if patient_uuid_value:
            existing = qs.filter(patient_uuid=patient_uuid_value).first()
            if existing:
                return existing
        return qs.filter(name__iexact=name.strip()).first()

    # Get or create the project
    project = _find_existing(proj_name)
    created = False
    if project is None:
        project = Project.objects.create(
            owner=owner,
            name=_unique_project_name(proj_name.strip(), owner),
            description=f"Auto-import from {foldername} on {now().date()}",
            patient_uuid=patient_uuid_value,
        )
        created = True
    elif not project.patient_uuid and patient_uuid_value:
        project.patient_uuid = patient_uuid_value
        project.save(update_fields=["patient_uuid"])

    # Seed labels once
    if hasattr(project, "labels") and project.labels.count() == 0:
        Label.objects.create(project=project, name="Negative", color="#EF4444")
        Label.objects.create(project=project, name="Positive", color="#22C55E")

    # Stats
    imported = skipped = missing = errors = 0
    if not dir_path.exists():
        return project, created, {"imported": 0, "skipped": 0, "missing": 1, "errors": 0}

    # Existing image names for idempotency
    existing_names = set(
        Image.objects.filter(project=project).values_list("name", flat=True)
    )

    exts = {".jpg", ".jpeg", ".png", ".bmp", ".gif", ".tif", ".tiff", ".webp"}

    # Iterate folder
    for fs_path in sorted(dir_path.glob("*")):
        # Skip subfolders named like depth*
        if fs_path.is_dir():
            if fs_path.name.lower().startswith("depth"):
                continue
            # ignore other subfolders here; only flat import
            continue

        if not fs_path.is_file():
            continue

        # Skip depth* images
        if fs_path.stem.lower().startswith("depth"):
            skipped += 1
            continue

        if fs_path.suffix.lower() not in exts:
            continue

        # Build stored name with rel_path_str when provided
        name = fs_path.name if not rel_path_str else f"{rel_path_str}/{fs_path.name}"
        if name in existing_names:
            skipped += 1
            continue

        try:
            with open(fs_path, "rb") as fh:
                img = Image(project=project, name=name)
                # change "image" if your FileField name differs
                img.image.save(name, File(fh), save=True)
            existing_names.add(name)
            imported += 1
        except Exception:
            errors += 1

    # Attach default ONNX if missing
    _attach_default_onnx_from_settings(project)

    return project, created, {
        "imported": imported,
        "skipped":  skipped,
        "missing":  missing,
        "errors":   errors,
    }

@login_required
@require_POST
def build_project_for_folder(request, subpath: str = ""):
    folder = _safe_media_path(subpath)
    if not folder.exists() or not folder.is_dir():
        raise Http404("Folder not found")

    # skip if this folder was "deleted" and marked ignored
    if folder.name in get_ignored_folders():
        messages.info(request, f'Skipped ignored folder: "{folder.name}"')
        return redirect("labeler:media_browse", subpath=subpath)

    if not _is_valid_patient_folder(folder.name):
        messages.warning(request, f"Skipped folder '{folder.name}'. Expected pattern <name>_<digits>.")
        return redirect("labeler:media_browse", subpath=subpath)

    base = Path(settings.MEDIA_ROOT).resolve()
    rel_path = str(folder.resolve().relative_to(base)).replace(os.sep, "/")

    try:
        project, created, stats = _create_or_get_project_for_folder(request, folder, rel_path)
    except ValueError:
        messages.warning(request, f"Folder '{folder.name}' does not match the expected pattern.")
        return redirect("labeler:media_browse", subpath=subpath)
    status = "created" if created else "updated"
    messages.success(
        request,
        f'Project {status}: "{project.name}". '
        f'Imported: {stats.get("imported", 0)}, '
        f'skipped: {stats.get("skipped", 0)}, '
        f'not found: {stats.get("missing", 0)}, '
        f'errors: {stats.get("errors", 0)}.'
    )
    return redirect("labeler:project_detail", pk=project.pk)

@login_required
@require_POST

def build_projects_bulk(request, subpath: str = ""):
    next_url = request.POST.get("next") or request.GET.get("next")
    root = _safe_media_path(subpath)
    if not root.exists() or not root.is_dir():
        raise Http404("Folder not found")

    base = Path(settings.MEDIA_ROOT).resolve()
    total_created = total_updated = total_imported = total_skipped = 0
    total_missing = total_errors = 0
    total_models_attached = 0

    ignored = get_ignored_folders()

    for child in sorted(root.iterdir(), key=lambda x: x.name.lower()):
        if not child.is_dir() or not _folder_has_images(child):
            continue
        if child.name in ignored:
            continue
        if not _is_valid_patient_folder(child.name):
            continue

        rel_path = str(child.resolve().relative_to(base)).replace(os.sep, "/")
        try:
            project, created, stats = _create_or_get_project_for_folder(request, child, rel_path)
        except ValueError as exc:
            print(f"[refresh] skipped {child.name}: {exc}")
            continue
        print(f"[refresh] processed {child.name}: {'created' if created else 'updated'} {project}")

        if created:
            total_created += 1
        else:
            total_updated += 1

        total_imported += stats.get("imported", 0)
        total_skipped  += stats.get("skipped", 0)
        total_missing  += stats.get("missing", 0)
        total_errors   += stats.get("errors", 0)

        # attach default ONNX if helper exists
        try:
            if _attach_default_onnx_from_settings(project):
                total_models_attached += 1
        except NameError:
            pass

    messages.info(
        request,
        f"Projects created: {total_created}, updated: {total_updated}. "
        f"Imported: {total_imported}, skipped: {total_skipped}, "
        f"not found: {total_missing}, errors: {total_errors}. "
        f"Models attached: {total_models_attached}."
    )

    if next_url:
        return redirect(next_url)

    return redirect(
        reverse("labeler:media_browse", kwargs={"subpath": subpath})
        if subpath else "labeler:media_browse_root"
    )

@login_required
def project_list(request):
    # 1) your existing queryset logic
    if request.user.is_superuser:
        projects = Project.objects.all().select_related("owner").order_by("-created_at")
        is_admin = True
    else:
        projects = Project.objects.filter(owner=request.user).order_by("-created_at")
        is_admin = False

    # 2) ⬇️ INSERT THIS BLOCK HERE (build patient_entries from MEDIA_ROOT)
    # --- IDENTICAL TO media_browse ---
    root = _safe_media_path("")  # MEDIA_ROOT resolved safely
    base = Path(settings.MEDIA_ROOT).resolve()
    media_url = settings.MEDIA_URL.rstrip("/") + "/"

    patient_entries = []
    for child in sorted(root.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
        if not child.is_dir():
            continue
        if not _folder_has_images(child):
            continue
        if not _is_valid_patient_folder(child.name):
            continue

        abs_child = child.resolve()
        rel_path  = str(abs_child.relative_to(base)).replace(os.sep, "/")

        # Up to 4 thumbs from inside the folder (same as media_browse)
        thumbs = []
        for f in sorted(child.iterdir(), key=lambda x: x.name.lower()):
            if f.is_file() and _is_image_path(f):
                thumbs.append(media_url + str(f.resolve().relative_to(base)).replace(os.sep, "/"))
                if len(thumbs) == 4:
                    break

        # Folder date (newest image inside; fallback to folder mtime)
        newest_ts = _newest_image_mtime(child)
        if newest_ts is None:
            newest_ts = child.stat().st_mtime
        date_human = datetime.fromtimestamp(newest_ts).strftime("%Y-%m-%d")

        # Parse patient fields from folder name (same rule)
        patient_name, patient_id = _parse_patient_from_folder(child.name)

        # Build entry for the template (use same keys you used in media_browse.html)
        patient_entries.append({
            "patient_name": patient_name,
            "patient_id": patient_id,
            "date": date_human,
            "thumbs": thumbs,
            "rel_subpath": rel_path,
            "open_href": reverse("labeler:media_browse", kwargs={"subpath": rel_path}),
        })

    # 3) return context including patient_entries
    return render(request, "labeler/patient_list.html", {
        "projects": projects,
        "is_admin": is_admin,
        "patient_entries": patient_entries,  # <-- make sure your template uses this
        "patients_data": [],
    })



class ProjectListView(LoginRequiredMixin, ListView):
    model = Project
    template_name = 'labeler/patient_list.html'
    context_object_name = 'projects'

    def _history_bounds(self):
        h = (self.request.GET.get("history") or "").lower()
        dfrom = self.request.GET.get("from") or ""
        dto   = self.request.GET.get("to") or ""

        now = timezone.now()
        start = end = None

        if h == "today":
            start = now.date()
            end   = now.date()
        elif h == "7d":
            start = (now - timedelta(days=7)).date()
            end   = now.date()
        elif h == "30d":
            start = (now - timedelta(days=30)).date()
            end   = now.date()
        elif h == "year":
            start = now.replace(month=1, day=1).date()
            end   = now.date()
        elif h == "custom":
            # expect YYYY-MM-DD
            start = dfrom or None
            end   = dto or None
        return start, end

    def get_queryset(self):
        if self.request.user.is_superuser:
            base = Project.all_objects.active()
        else:
            base = Project.objects.filter(owner=self.request.user)

        # apply history filter on created_at (date)
        start, end = self._history_bounds()
        if start:
            base = base.filter(created_at__date__gte=start)
        if end:
            base = base.filter(created_at__date__lte=end)

        qs = base.annotate(
            total_images=Count('images', distinct=True),
            labeled_images=Sum(
                Case(
                    When(images__is_annotated=True, then=1),
                    default=0,
                    output_field=IntegerField()
                )
            ),
            positive_hits=Count(
                'images__annotations',
                filter=Q(images__annotations__label__name__iexact="Positive"),
                distinct=True,
            ),
        ).annotate(
            unlabeled_images=Case(
                When(total_images__gt=0, then=F('total_images') - F('labeled_images')),
                default=0,
                output_field=IntegerField()
            ),
            label_pct=Case(
                When(total_images__gt=0, then=100 * F('labeled_images') / F('total_images')),
                default=0,
                output_field=IntegerField()
            ),
        ).order_by('-created_at')
        return qs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        is_admin = self.request.user.is_superuser
        ctx['is_admin'] = is_admin

        scope = Project.all_objects.active() if is_admin else Project.objects.filter(owner=self.request.user)

        # apply same bounds to KPIs
        start, end = self._history_bounds()
        if start:
            scope = scope.filter(created_at__date__gte=start)
        if end:
            scope = scope.filter(created_at__date__lte=end)

        now = timezone.now()
        week_ago = now - timedelta(days=7)

        ctx['kpi'] = {
            'total_projects': scope.count(),
            'new_projects_7d' : scope.filter(created_at__gte=week_ago).count(),
            'total_images'    : Image.objects.filter(project__in=scope).count(),
            'total_labeled'   : Image.objects.filter(project__in=scope, is_annotated=True).count(),
        }

        # echo current filter to template
        ctx['history'] = self.request.GET.get("history", "")
        ctx['from']    = self.request.GET.get("from", "")
        ctx['to']      = self.request.GET.get("to", "")
        return ctx

@login_required
def attach_existing_model(request, pk):
    project = (get_object_or_404(Project, pk=pk)
               if request.user.is_superuser
               else get_object_or_404(Project, pk=pk, owner=request.user))

    if request.method == "POST":
        form = AttachExistingModelForm(request.POST)
        if form.is_valid():
            rel = form.cleaned_data["existing_model"]            # media-relative path
            fs_path = (Path(settings.MEDIA_ROOT) / rel).resolve()
            if not fs_path.is_file():
                messages.error(request, "Model file not found.")
                return redirect("labeler:project_detail", pk=project.pk)

            if project.onnx_model:
                project.onnx_model.delete(save=False)

            with open(fs_path, "rb") as fh:
                project.onnx_model.save(fs_path.name, File(fh), save=True)

            messages.success(request, "Model attached to project.")
            return redirect("labeler:project_detail", pk=project.pk)
    else:
        form = AttachExistingModelForm()

    return render(request, "labeler/model_attach.html", {
        "project": project, "form": form, "is_admin": request.user.is_superuser
    }) 
class PatientListView(LoginRequiredMixin, ListView):
    model = Patient  # if you prefer not to add the proxy yet, use Project
    template_name = "labeler/patient_list.html"
    context_object_name = "patients"
    paginate_by = 10

    def get_queryset(self):
        qs = super().get_queryset().annotate(
            total_images=Count('images', distinct=True),
            labeled_images=Count(
                'images',
                filter=Q(images__is_annotated=True),
                distinct=True,
            ),
            positive_hits=Count(
                'images__annotations',
                filter=Q(images__annotations__label__name__iexact="Positive"),
                distinct=True,
            ),
        )
        if not self.request.user.is_superuser:
            qs = qs.filter(owner=self.request.user)
        q = self.request.GET.get("q")
        if q:
            qs = qs.filter(name__icontains=q)
        qs = _apply_date_range(qs, self.request)
        return qs.order_by("-created_at")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        base = self.get_queryset()
        ctx["totals"] = {
            "total": base.count(),
            "images": base.aggregate(total=Count('images', distinct=True))["total"] or 0,
            "labeled": base.aggregate(total=Count('images', filter=Q(images__is_annotated=True), distinct=True))["total"] or 0,
            "positive": base.filter(positive_hits__gt=0).count(),
        }
        name_map = {}
        for pat in base:
            raw = pat.name or ""
            parts = [p.strip() for p in raw.split("—", 1)]
            name_id_part = parts[0]
            history = parts[1] if len(parts) > 1 else ""

            eq_match = re.match(r"^(.*?)\\s*\\(\\s*ID[:=]?\\s*([^\\)]+)\\)", name_id_part, re.IGNORECASE)
            paren_match = re.match(r"^(.*?)\\s*\\(([^\\)]+)\\)", name_id_part)

            if eq_match:
                display_name = eq_match.group(1).strip()
                patient_id = eq_match.group(2).strip()
            elif paren_match:
                display_name = paren_match.group(1).strip()
                patient_id = paren_match.group(2).strip()
            else:
                display_name = name_id_part.strip()
                patient_id = ""

            name_map[pat.pk] = {
                "display_name": display_name or raw,
                "patient_id": patient_id,
                "history": history,
            }

        ctx["name_map"] = name_map
        ctx["patients_data"] = [
            (
                pat,
                name_map.get(pat.pk, {}),
            )
            for pat in ctx["patients"]
        ]
        ctx["date_from"] = self.request.GET.get("date_from", "")
        ctx["date_to"] = self.request.GET.get("date_to", "")
        return ctx
import re

# def _patient_media_folder(patient):
#     # Expect: "Steve (6543321) — 2025-10-17_14"
#     m = re.match(r'^(.*?)\s*\((\d+)\)', str(patient.name))
#     if m:
#         name = m.group(1).strip()
#         num  = m.group(2)
#         return f"{name}_{num}"          # -> "Steve_6543321"
#     return f"{patient.name}_{patient.id}"  # fallback

def _patient_media_folder(patient):
    # parse: "Name (12345) — anything"
    m = re.match(r'^(.*?)\s*\((\d+)\)', str(patient.name))
    if m:
        base_name = f"{m.group(1).strip()}_{m.group(2)}"
    else:
        base_name = f"{patient.name}_{patient.id}"

    def variants(s: str):
        if not s:
            return [s]
        first = s[0]
        return [s, first.lower() + s[1:], first.upper() + s[1:]]

    media = Path(settings.MEDIA_ROOT)
    for v in variants(base_name):
        if (media / v).is_dir():
            return v
    return base_name
  
class PatientDeleteView(DeleteView):
    model = Patient
    template_name = "labeler/patient_confirm_delete.html"
    success_url = reverse_lazy("labeler:patient-list")

    def post(self, request, *args, **kwargs):
        # ensure DeleteView calls delete()
        return self.delete(request, *args, **kwargs)

    def delete(self, request, *args, **kwargs):
        self.object = self.get_object()
        name = str(self.object)
        print(f"[patient delete] request method: {request.method}")
        for media_dir in project_media_dirs(self.object):
            print(f"[patient delete] checking {media_dir}")
            if media_dir.exists():
                print(f"[patient delete] removing {media_dir}")
                shutil.rmtree(media_dir, ignore_errors=True)
        self.object.delete()
        messages.success(request, f"Patient '{name}' deleted successfully.")
        return redirect(self.success_url)
def _attach_default_onnx(project) -> bool:
    """
    If project has no ONNX file, attach settings.DEFAULT_ONNX_MODEL.
    Returns True if a file was attached.
    """
    # change "onnx_model" below if your FileField has a different name
    if getattr(project, "onnx_model", None) and project.onnx_model:
        return False

    p = getattr(settings, "DEFAULT_ONNX_MODEL", None)
    if not p:
        return False

    fs = Path(p)
    if not fs.is_file():
        return False

    with open(fs, "rb") as fh:
        project.onnx_model.save(fs.name, File(fh), save=True)
    return True
def patient_list(request):
    qs = Patient.objects.all()
    if request.user.is_authenticated:
        if not request.user.is_superuser:
            qs = qs.filter(owner=request.user)
    else:
        qs = qs.none()
    search = request.GET.get("q")
    if search:
        qs = qs.filter(name__icontains=search)
    qs = _apply_date_range(qs, request)
    return render(request, "labeler/patient_list.html", {"patients": qs})

@require_POST
def patient_hide(request, pk):
    get_object_or_404(Patient, pk=pk)  # guard
    hide_id(pk)
    messages.info(request, "Patient hidden.")
    return redirect("labeler:patient-list")

@require_POST
def patient_unhide(request, pk):
    get_object_or_404(Patient, pk=pk)
    unhide_id(pk)
    messages.info(request, "Patient restored.")
    return redirect("labeler:patient-list")
