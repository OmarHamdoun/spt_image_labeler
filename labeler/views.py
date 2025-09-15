from django.shortcuts import render, get_object_or_404, redirect
from django.urls import reverse_lazy, reverse
from django.views.generic import (
    ListView, DetailView, CreateView, UpdateView, DeleteView, TemplateView
)
from django.http import (
    JsonResponse, HttpResponseServerError, HttpResponseNotFound, HttpResponse
)
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import UserCreationForm
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.files import File
# --- Media browser (login protected) ---
import os
from pathlib import Path
from django.conf import settings
from django.http import Http404, FileResponse
from django.contrib.auth.decorators import login_required
from django.shortcuts import render

# views.py
import os
from pathlib import Path
from django.conf import settings
from django.http import Http404, FileResponse
from django.contrib.auth.decorators import login_required
from django.shortcuts import render, redirect


import os
import re
import json
import zipfile
import tempfile
import logging
import requests

from .models import Project, Image, Annotation, Label
from .forms import ProjectForm, ImageUploadForm, LabelForm, ModelUploadForm
from .utils.inference import run_rectangle_detection, compare_annotations

logger = logging.getLogger(__name__)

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
    form_class = UserCreationForm
    success_url = reverse_lazy('login')
    template_name = 'labeler/auth/signup.html'

    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(self.request, 'Account created successfully! Please log in.')
        return response

# ======================== Project Views ========================

from django.forms import formset_factory
LabelFormSet = formset_factory(LabelForm, extra=1, can_delete=True, min_num=1, validate_min=True)

class ProjectListView(LoginRequiredMixin, ListView):
    model = Project
    template_name = 'labeler/project_list.html'
    context_object_name = 'projects'

    def get_queryset(self):
        qs = Project.objects.order_by('-created_at')
        if not self.request.user.is_superuser:
            qs = qs.filter(owner=self.request.user)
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
        return ctx

    def get_queryset(self):
        return Project.objects.all() if self.request.user.is_superuser else Project.objects.filter(owner=self.request.user)

class ProjectCreateView(LoginRequiredMixin, CreateView):
    model = Project
    form_class = ProjectForm
    template_name = 'labeler/project_create.html'
    success_url = reverse_lazy('labeler:project_list')

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx['label_formset'] = LabelFormSet(self.request.POST or None, prefix='labels')
        return ctx

    def form_valid(self, form):
        form.instance.owner = self.request.user
        ctx = self.get_context_data()
        label_formset = ctx['label_formset']

        if label_formset.is_valid():
            self.object = form.save()
            for lf in label_formset:
                if not lf.cleaned_data.get('DELETE', False) and lf.cleaned_data.get('name'):
                    Label.objects.create(
                        project=self.object,
                        name=lf.cleaned_data['name'],
                        color=lf.cleaned_data['color']
                    )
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
        return Project.objects.all() if self.request.user.is_superuser else Project.objects.filter(owner=self.request.user)

class ProjectDeleteView(LoginRequiredMixin, DeleteView):
    model = Project
    template_name = 'labeler/project_confirm_delete.html'
    success_url = reverse_lazy('labeler:project_list')

    def delete(self, request, *args, **kwargs):
        messages.success(request, 'Project deleted successfully.')
        return super().delete(request, *args, **kwargs)

    def get_queryset(self):
        return Project.objects.all() if self.request.user.is_superuser else Project.objects.filter(owner=self.request.user)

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
            annotations.append({
                "label_id": ann.label.id,
                "label_name": ann.label.name,
                "x": float(ann.x), "y": float(ann.y),
                "width": float(ann.width), "height": float(ann.height),
                "color": ann.label.color, "is_manual": ann.is_manual,
                "confidence": ann.confidence,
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

# Small utility endpoint some UIs call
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

    try:
        image = (get_object_or_404(Image, pk=image_pk)
                 if request.user.is_superuser
                 else get_object_or_404(Image, pk=image_pk, project__owner=request.user))
    except Exception:
        image = (get_object_or_404(Image, pk=image_pk)
                 if request.user.is_superuser
                 else get_object_or_404(Image, pk=image_pk, project__owner=request.user))

    try:
        data = json.loads(request.body)
        annotations = data.get('annotations', [])
        valid_label_ids = set(Label.objects.filter(project=image.project).values_list('id', flat=True))

        Annotation.objects.filter(image=image, is_manual=True).delete()

        created = 0
        for ann in annotations:
            try:
                label_id = int(ann.get('label_id'))
                if label_id not in valid_label_ids:
                    continue
                Annotation.objects.create(
                    image=image, label_id=label_id,
                    x=float(ann.get('x', 0)), y=float(ann.get('y', 0)),
                    width=float(ann.get('width', 0)), height=float(ann.get('height', 0)),
                    is_manual=True
                )
                created += 1
            except (ValueError, TypeError):
                continue

        image.is_annotated = created > 0
        image.is_manually_labeled = True
        image.save(update_fields=['is_annotated', 'is_manually_labeled'])

        return JsonResponse({'status': 'success', 'message': f'Successfully saved {created} annotations', 'saved_count': created})
    except Exception as e:
        return JsonResponse({'status': 'error', 'message': f'Error saving annotations: {e}'}, status=400)

from django.db import transaction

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

    # ------- Inverse labeling (no buttons) -------
    # If the project has exactly two labels, flip all auto detections to the "other" label.
    labels = list(image.project.labels.all())
    if len(labels) == 2 and n > 0:
        auto_qs = image.annotations.filter(is_manual=False)
        # Find the "other" label relative to the first auto annotation's label
        first_auto = auto_qs.first()
        if first_auto is not None:
            other_label = labels[0] if first_auto.label_id == labels[1].id else labels[1]
            with transaction.atomic():
                auto_qs.update(label=other_label)
        message = (message or "Auto-detect ok") + " (inverse applied)"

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
            if self.request.user.is_superuser:
                ctx['projects'] = Project.objects.all().order_by('-created_at')[:5]
                ctx['total_projects'] = Project.objects.count()
            else:
                ctx['projects'] = Project.objects.filter(owner=self.request.user).order_by('-created_at')[:5]
                ctx['total_projects'] = Project.objects.filter(owner=self.request.user).count()
            ctx['is_admin'] = self.request.user.is_superuser
        else:
            ctx['projects'] = []
            ctx['total_projects'] = 0
        return ctx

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

# ======================== Home ========================
import os
from django.conf import settings
from django.core.files import File
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_POST

from .models import Project, Image
from .utils.inference import run_rectangle_detection  # if you want auto-detect after import (optional)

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
        if not fs_path.startswith(os.path.abspath(settings.MEDIA_ROOT)):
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
                # Save into the model's FileField, so it’s managed by Django
                img.image.save(name, django_file, save=True)

            # (Optional) run auto-detection after import
            # if project.onnx_model:
            #     run_rectangle_detection(img)

            imported += 1
        except Exception:
            errors += 1

    msg = f"Imported: {imported}"
    if skipped:  msg += f", skipped (exists): {skipped}"
    if missing:  msg += f", not found: {missing}"
    if errors:   msg += f", errors: {errors}"
    messages.info(request, msg)
    return redirect('labeler:project_detail', pk=project.pk)


def _safe_media_path(subpath: str) -> Path:
    base = Path(settings.MEDIA_ROOT).resolve()
    target = (base / subpath).resolve()
    if base not in target.parents and base != target:
        raise Http404("Out of media root")
    return target

@login_required
def media_browse(request, subpath=""):
    p = _safe_media_path(subpath)
    if not p.exists():
        raise Http404("Not found")

    if p.is_file():
        # stream file (optional; if you only want listing, redirect to parent)
        return FileResponse(open(p, "rb"))

    # directory listing
    entries = []
    for child in sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
        entries.append({
            "name": child.name + ("/" if child.is_dir() else ""),
            "is_dir": child.is_dir(),
            "href": (request.path.rstrip("/") + "/" + child.name) if subpath else (request.path.rstrip("/") + "/" + child.name),
        })

    # parent link
    parent_href = None
    if subpath:
        parent_href = request.path.rstrip("/").rsplit("/", 1)[0] or (request.path.rstrip("/"))

    rel = str(Path(subpath)) if subpath else ""
    return render(request, "labeler/media_browse.html", {
        "rel": rel,
        "entries": entries,
        "parent_href": parent_href,
    })


def _safe_media_path(subpath: str) -> Path:
    base = Path(settings.MEDIA_ROOT).resolve()
    target = (base / subpath).resolve()
    if base not in target.parents and base != target:
        raise Http404("Out of media root")
    return target

@login_required
def media_browse(request, subpath=""):
    p = _safe_media_path(subpath)
    if not p.exists():
        raise Http404("Not found")

    if p.is_file():
        # Stream the file (or replace with redirect to p.relative_to(MEDIA_ROOT) via MEDIA_URL)
        return FileResponse(open(p, "rb"))

    # Build directory listing
    entries = []
    for child in sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
        entries.append({
            "name": child.name + ("/" if child.is_dir() else ""),
            "is_dir": child.is_dir(),
            "href": request.path.rstrip("/") + "/" + child.name
        })

    # parent link
    parent_href = None
    if subpath:
        parent_href = request.path.rstrip("/").rsplit("/", 1)[0] or request.path.rstrip("/")

    rel = str(Path(subpath)) if subpath else ""
    return render(request, "labeler/media_browse.html", {
        "rel": rel,
        "entries": entries,
        "parent_href": parent_href,
    })



def _safe_media_path(subpath: str) -> Path:
    base = Path(settings.MEDIA_ROOT).resolve()
    target = (base / subpath).resolve()
    if base not in target.parents and base != target:
        raise Http404("Out of media root")
    return target

@login_required
def media_browse(request, subpath=""):
    p = _safe_media_path(subpath)
    if not p.exists():
        raise Http404("Not found")

    # if it's a file, stream it (or you can redirect to MEDIA_URL + rel)
    if p.is_file():
        return FileResponse(open(p, "rb"))

    media_url = settings.MEDIA_URL.rstrip("/") + "/"
    base = Path(settings.MEDIA_ROOT).resolve()
    project_id = request.GET.get("project")  # optional, used to show Import form

    # Build listing (dirs first)
    entries = []
    for child in sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
        rel_path = str((child.resolve()).relative_to(base)).replace(os.sep, "/")
        rel_url = media_url + rel_path
        entries.append({
            "name": child.name + ("/" if child.is_dir() else ""),
            "is_dir": child.is_dir(),
            "href": request.path.rstrip("/") + "/" + child.name,
            "rel_url": rel_url,  # used for import
        })

    # parent link
    parent_href = None
    if subpath:
        parent_href = request.path.rstrip("/").rsplit("/", 1)[0] or request.path.rstrip("/")

    rel = str(Path(subpath)) if subpath else ""
    return render(request, "labeler/media_browse.html", {
        "rel": rel,
        "entries": entries,
        "parent_href": parent_href,
        "project_id": project_id,
    })

# --- Media browser (login protected) ---
import os
from pathlib import Path
from django.conf import settings
from django.http import Http404, FileResponse
from django.contrib.auth.decorators import login_required
from django.shortcuts import render, get_object_or_404, redirect
from django.contrib import messages
from django.core.files import File

from .models import Project, Image

ALLOWED_IMPORT_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp"}

def _safe_media_path(subpath: str) -> Path:
    base = Path(settings.MEDIA_ROOT).resolve()
    target = (base / subpath).resolve()
    if base not in target.parents and base != target:
        raise Http404("Out of media root")
    return target

@login_required
def media_browse(request, subpath=""):
    """
    List MEDIA_ROOT contents with optional ?project=<id> so we can import either
    selected files or the entire folder into that project.
    """
    p = _safe_media_path(subpath)
    if not p.exists():
        raise Http404("Not found")

    # Stream a file if clicked directly (optional)
    if p.is_file():
        return FileResponse(open(p, "rb"))

    media_url = settings.MEDIA_URL.rstrip("/") + "/"
    base = Path(settings.MEDIA_ROOT).resolve()
    project_id = request.GET.get("project")  # optional; enables import UI

    # Build listing (directories first)
    entries = []
    for child in sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
        rel_path = str((child.resolve()).relative_to(base)).replace(os.sep, "/")
        rel_url = media_url + rel_path
        entries.append({
            "name": child.name + ("/" if child.is_dir() else ""),
            "is_dir": child.is_dir(),
            "href": request.path.rstrip("/") + "/" + child.name,
            "rel_url": rel_url,  # used for import (files only)
        })

    # parent breadcrumb
    parent_href = None
    if subpath:
        parent_href = request.path.rstrip("/").rsplit("/", 1)[0] or request.path.rstrip("/")

    rel = str(Path(subpath)) if subpath else ""
    return render(request, "labeler/media_browse.html", {
        "rel": rel,
        "entries": entries,
        "parent_href": parent_href,
        "project_id": project_id,
        "current_subpath": subpath,  # for "Import this folder"
    })


@login_required
def import_media_folder(request, project_pk, subpath):
    """
    Import every allowed image in the given folder (non-recursive by default).
    Add ?recursive=1 to include subfolders.
    """
    # Permissions: superuser any project; others own project
    project = (get_object_or_404(Project, pk=project_pk)
               if request.user.is_superuser
               else get_object_or_404(Project, pk=project_pk, owner=request.user))

    folder = _safe_media_path(subpath)
    if not folder.exists() or not folder.is_dir():
        raise Http404("Folder not found")

    recursive = request.GET.get("recursive") in {"1", "true", "yes", "on"}
    base = Path(settings.MEDIA_ROOT).resolve()

    # Collect files
    paths = []
    if recursive:
        for file in folder.rglob("*"):
            if file.is_file() and file.suffix.lower() in ALLOWED_IMPORT_EXTS:
                paths.append(file)
    else:
        for file in folder.iterdir():
            if file.is_file() and file.suffix.lower() in ALLOWED_IMPORT_EXTS:
                paths.append(file)

    imported = skipped = missing = errors = 0

    for file in paths:
        fs_path = str(file.resolve())
        if not fs_path.startswith(str(base)):
            errors += 1
            continue
        if not os.path.isfile(fs_path):
            missing += 1
            continue

        name = file.name
        if project.images.filter(name=name).exists():
            skipped += 1
            continue

        try:
            with open(fs_path, "rb") as fh:
                img = Image(project=project, name=name)
                img.image.save(name, File(fh), save=True)
            imported += 1
        except Exception:
            errors += 1

    msg = f"Imported: {imported}"
    if skipped:  msg += f", skipped (exists): {skipped}"
    if missing:  msg += f", not found: {missing}"
    if errors:   msg += f", errors: {errors}"
    messages.info(request, msg)

    return redirect("labeler:project_detail", pk=project.pk)

class HomeView(TemplateView):
    template_name = 'labeler/home.html'
