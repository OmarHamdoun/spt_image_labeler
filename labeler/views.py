from django.shortcuts import render, get_object_or_404, redirect
from django.urls import reverse_lazy, reverse
from django.views.generic import ListView, DetailView, CreateView, UpdateView, DeleteView, TemplateView
from django.http import JsonResponse, HttpResponseServerError
from django.views.decorators.csrf import csrf_exempt
from django.contrib import messages
from django.forms import formset_factory
from django.views.decorators.http import require_POST
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import UserCreationForm
from django.core.exceptions import PermissionDenied
import re, tempfile, requests
from django.core.files import File
from django.views.decorators.http import require_POST
import json
import numpy as np
from .models import Project, Image, Annotation, Label
from .forms import ProjectForm, ImageUploadForm, LabelForm, ModelUploadForm
from .utils.inference import run_rectangle_detection, compare_annotations

# ====================== Error Handlers ======================
def handler404(request, exception):
    return render(request, '404.html', status=404)

def handler500(request):
    return render(request, '500.html', status=500)

# ===================== Authentication Views =====================
class SignUpView(CreateView):
    form_class = UserCreationForm
    success_url = reverse_lazy('login')
    template_name = 'labeler/signup.html'

    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(self.request, 'Account created successfully! Please log in.')
        return response

# ======================== Project Views ========================
class ProjectListView(LoginRequiredMixin, ListView):
    model = Project
    template_name = 'labeler/project_list.html'
    context_object_name = 'projects'
    
    def get_queryset(self):
        queryset = Project.objects.order_by('-created_at')
        if not self.request.user.is_superuser:
            queryset = queryset.filter(owner=self.request.user)
        return queryset
    
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['is_admin'] = self.request.user.is_superuser
        return context

class ProjectDetailView(LoginRequiredMixin, DetailView):
    model = Project
    template_name = 'labeler/project_detail.html'
    context_object_name = 'project'
    
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['images'] = self.object.images.all()
        context['labels'] = self.object.labels.all()
        context['is_admin'] = self.request.user.is_superuser
        return context

    def get_queryset(self):
        if self.request.user.is_superuser:
            return Project.objects.all()
        return Project.objects.filter(owner=self.request.user)

LabelFormSet = formset_factory(LabelForm, extra=1, can_delete=True, min_num=1, validate_min=True)

class ProjectCreateView(LoginRequiredMixin, CreateView):
    model = Project
    form_class = ProjectForm
    template_name = 'labeler/project_create.html'
    success_url = reverse_lazy('labeler:project_list')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        if self.request.POST:
            context['label_formset'] = LabelFormSet(self.request.POST, prefix='labels')
        else:
            context['label_formset'] = LabelFormSet(prefix='labels')
        return context

    def form_valid(self, form):
        form.instance.owner = self.request.user
        context = self.get_context_data()
        label_formset = context['label_formset']
        
        if label_formset.is_valid():
            self.object = form.save()
            for label_form in label_formset:
                if not label_form.cleaned_data.get('DELETE', False) and label_form.cleaned_data.get('name'):
                    Label.objects.create(
                        project=self.object,
                        name=label_form.cleaned_data['name'],
                        color=label_form.cleaned_data['color']
                    )
            messages.success(self.request, 'Project created successfully!')
            return super().form_valid(form)
        else:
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
            return Project.objects.all()
        return Project.objects.filter(owner=self.request.user)

class ProjectDeleteView(LoginRequiredMixin, DeleteView):
    model = Project
    template_name = 'labeler/project_confirm_delete.html'
    success_url = reverse_lazy('labeler:project_list')

    def delete(self, request, *args, **kwargs):
        messages.success(request, 'Project deleted successfully!')
        return super().delete(request, *args, **kwargs)

    def get_queryset(self):
        if self.request.user.is_superuser:
            return Project.objects.all()
        return Project.objects.filter(owner=self.request.user)

@login_required
@require_POST
def make_template(request, pk):
    if request.user.is_superuser:
        proj = get_object_or_404(Project, pk=pk)
    else:
        proj = get_object_or_404(Project, pk=pk, owner=request.user)
    
    if not proj.is_template and proj.onnx_model:
        messages.error(request, 'Cannot make a project with an ONNX model into a template. Please remove the model first.')
        return redirect('labeler:project_detail', pk=pk)
    
    proj.is_template = not proj.is_template
    proj.save(update_fields=['is_template'])
    state = "now a template" if proj.is_template else "removed from templates"
    messages.success(request, f'"{proj.name}" is {state}.')
    
    # Redirect back to the appropriate list view
    if 'next' in request.GET:
        return redirect(request.GET['next'])
    return redirect('labeler:project_list')

# ======================== Image Views ========================
@login_required
def image_upload(request, project_pk):
    project = get_object_or_404(Project, pk=project_pk) if request.user.is_superuser else get_object_or_404(Project, pk=project_pk, owner=request.user)
    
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
        context = super().get_context_data(**kwargs)
        image = self.object
        
        context['detection_classes'] = [
            {"id": label.id, "name": label.name, "color": label.color}
            for label in image.project.labels.all()
        ]
        
        annotations = []
        for ann in image.annotations.all().select_related('label'):
            annotations.append({
                "label_id": ann.label.id,
                "label_name": ann.label.name,
                "x": float(ann.x),
                "y": float(ann.y),
                "width": float(ann.width),
                "height": float(ann.height),
                "color": ann.label.color,
                "is_manual": ann.is_manual,
                "confidence": ann.confidence
            })
            
        context['existing_annotations'] = json.dumps(annotations)
        
        if not image.width or not image.height:
            image.save()
            
        context['image_width'] = image.width
        context['image_height'] = image.height
        
        all_images = image.project.images.order_by('id')
        image_ids = list(all_images.values_list('id', flat=True))
        current_index = image_ids.index(image.id)
        
        context['prev_image'] = all_images[current_index - 1] if current_index > 0 else None
        context['next_image'] = all_images[current_index + 1] if current_index < len(image_ids) - 1 else None
        context['is_admin'] = self.request.user.is_superuser
        
        # Add comparison data if both annotation types exist
        if image.annotations.filter(is_manual=True).exists() and image.annotations.filter(is_manual=False).exists():
            context['comparison_results'] = compare_annotations(image)
        
        return context

    def get_queryset(self):
        if self.request.user.is_superuser:
            return Image.objects.all()
        return Image.objects.filter(project__owner=self.request.user)

@login_required
def delete_image(request, pk):
    image = get_object_or_404(Image, pk=pk) if request.user.is_superuser else get_object_or_404(Image, pk=pk, project__owner=request.user)
    project_pk = image.project.pk
    if request.method == 'POST':
        image.delete()
        messages.success(request, 'Image deleted successfully.')
    return redirect('labeler:project_detail', pk=project_pk)

# ===================== Annotation Views =====================
@csrf_exempt
@login_required
def save_annotations(request, image_pk):
    if request.method == 'POST':
        try:
            image = get_object_or_404(Image, pk=image_pk) if request.user.is_superuser else get_object_or_404(Image, pk=image_pk, project__owner=request.user)
            
            data = json.loads(request.body)
            annotations = data.get('annotations', [])
            
            valid_label_ids = set(Label.objects.filter(project=image.project).values_list('id', flat=True))
            
            # Delete existing manual annotations only
            Annotation.objects.filter(image=image, is_manual=True).delete()
            
            created_count = 0
            for ann in annotations:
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
                        is_manual=True
                    )
                    created_count += 1
                except (ValueError, TypeError):
                    continue
            
            # Update image status
            image.is_annotated = created_count > 0
            image.is_manually_labeled = True
            image.save(update_fields=['is_annotated', 'is_manually_labeled'])
            
            return JsonResponse({
                'status': 'success',
                'message': f'Successfully saved {created_count} annotations',
                'saved_count': created_count
            })
        except Exception as e:
            return JsonResponse({
                'status': 'error',
                'message': f'Error saving annotations: {str(e)}'
            }, status=400)
    
    return JsonResponse({
        'status': 'error',
        'message': 'Only POST requests are allowed'
    }, status=405)

@csrf_exempt
@login_required
def auto_detect(request, image_pk):
    if request.method != "POST":
        return JsonResponse({"error": "POST only"}, status=405)
    
    image = get_object_or_404(Image, pk=image_pk) if request.user.is_superuser else get_object_or_404(Image, pk=image_pk, project__owner=request.user)
    
    # First delete any existing auto-detections
    image.annotations.filter(is_manual=False).delete()
    
    success, n, message = run_rectangle_detection(image)
    
    if success:
        return JsonResponse({
            "status": "success",
            "created": n,
            "message": message,
            "is_manual": False
        })
    else:
        return JsonResponse({
            "status": "error",
            "message": message
        }, status=400)
    
@login_required
def compare_annotations_view(request, image_pk):
    image = get_object_or_404(Image, pk=image_pk) if request.user.is_superuser else get_object_or_404(Image, pk=image_pk, project__owner=request.user)
    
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
        project = get_object_or_404(Project, pk=self.kwargs['project_pk']) if self.request.user.is_superuser else get_object_or_404(Project, pk=self.kwargs['project_pk'], owner=self.request.user)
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
        if self.request.user.is_superuser:
            return Label.objects.all()
        return Label.objects.filter(project__owner=self.request.user)

class LabelDeleteView(LoginRequiredMixin, DeleteView):
    model = Label
    template_name = 'labeler/label_confirm_delete.html'
    
    def get_success_url(self):
        messages.success(self.request, 'Label deleted successfully!')
        return reverse('labeler:project_detail', kwargs={'pk': self.object.project.pk})

    def get_queryset(self):
        if self.request.user.is_superuser:
            return Label.objects.all()
        return Label.objects.filter(project__owner=self.request.user)

# ======================== Home View ========================
class HomeView(TemplateView):
    template_name = 'labeler/home.html'
    
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        if self.request.user.is_authenticated:
            if self.request.user.is_superuser:
                context['projects'] = Project.objects.all().order_by('-created_at')[:5]
                context['total_projects'] = Project.objects.count()
            else:
                context['projects'] = Project.objects.filter(owner=self.request.user).order_by('-created_at')[:5]
                context['total_projects'] = Project.objects.filter(owner=self.request.user).count()
            context['is_admin'] = self.request.user.is_superuser
        else:
            context['projects'] = []
            context['total_projects'] = 0
        return context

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
        if self.request.user.is_superuser:
            return Project.objects.all()
        return Project.objects.filter(owner=self.request.user)

@login_required
def upload_large_model(request, pk):
    """
    Handle large ONNX model file uploads (up to 200MB)
    """
    project = get_object_or_404(Project, pk=pk) if request.user.is_superuser else get_object_or_404(Project, pk=pk, owner=request.user)
    
    if request.method == 'POST' and request.FILES.get('onnx_model'):
        try:
            # Delete existing model if it exists
            if project.onnx_model:
                project.onnx_model.delete(save=False)
            
            # Save new model
            project.onnx_model = request.FILES['onnx_model']
            project.save()
            
            return JsonResponse({
                'status': 'success',
                'message': 'Model uploaded successfully',
                'file_size': project.onnx_model.size
            })
        except Exception as e:
            return JsonResponse({'status': 'error', 'message': str(e)}, status=500)
    
    return JsonResponse({'status': 'error', 'message': 'Invalid request'}, status=400)

@login_required
def upload_model(request, pk):
    """
    Regular model upload view (for smaller files)
    """
    project = get_object_or_404(Project, pk=pk) if request.user.is_superuser else get_object_or_404(Project, pk=pk, owner=request.user)
    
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
                messages.error(request, f"Error saving file: {str(e)}")
        else:
            for field, errors in form.errors.items():
                for error in errors:
                    messages.error(request, f"{field}: {error}")
    else:
        form = ModelUploadForm()
    
    return render(request, 'labeler/model_upload.html', {
        'project': project,
        'form': form,
        'is_admin': request.user.is_superuser
    })
# ====================== API Endpoints ======================
@login_required
def get_image_dimensions(request, pk):
    try:
        image = Image.objects.get(pk=pk) if request.user.is_superuser else Image.objects.get(pk=pk, project__owner=request.user)
        return JsonResponse({
            'status': 'success',
            'width': image.width,
            'height': image.height
        })
    except Image.DoesNotExist:
        return JsonResponse({
            'status': 'error',
            'message': 'Image not found'
        }, status=404)
# Add this to your existing views.py
from django.contrib.admin.views.decorators import staff_member_required
from django.http import HttpResponse
import zipfile
import tempfile
import os
@staff_member_required
def export_project_yolov5(request, project_id):
    """
    Export project data in YOLOv5 format
    Returns a zip file with:
    - images/ directory
    - labels/ directory
    - dataset.yaml file
    """
    project = get_object_or_404(Project, id=project_id)
    
    try:
        with tempfile.TemporaryDirectory() as temp_dir:
            # Create dataset structure
            dataset_dir = os.path.join(temp_dir, 'dataset')
            os.makedirs(dataset_dir, exist_ok=True)
            
            # Create required directories
            images_dir = os.path.join(dataset_dir, 'images')
            labels_dir = os.path.join(dataset_dir, 'labels')
            os.makedirs(images_dir, exist_ok=True)
            os.makedirs(labels_dir, exist_ok=True)
            
            # Create dataset.yaml
            yaml_content = f"path: ../dataset\ntrain: images\nval: images\nnames:\n"
            for i, label in enumerate(project.labels.all()):
                yaml_content += f"  {i}: {label.name}\n"
            
            with open(os.path.join(dataset_dir, 'dataset.yaml'), 'w') as f:
                f.write(yaml_content)
            
            # Process images and annotations
            for image in project.images.all():
                # Save image
                img_path = os.path.join(images_dir, image.name)
                with open(img_path, 'wb') as f:
                    f.write(image.image.read())
                
                # Create label file
                label_path = os.path.join(labels_dir, os.path.splitext(image.name)[0] + '.txt')
                with open(label_path, 'w') as f:
                    for ann in image.annotations.filter(is_manual=True):  # Only export manual annotations
                        # Convert to YOLO format
                        x_center = (ann.x + ann.width/2) / image.width
                        y_center = (ann.y + ann.height/2) / image.height
                        width = ann.width / image.width
                        height = ann.height / image.height
                        
                        # Get class index
                        class_id = list(project.labels.all()).index(ann.label)
                        
                        f.write(f"{class_id} {x_center:.6f} {y_center:.6f} {width:.6f} {height:.6f}\n")
            
            # Create zip file
            temp_zip = tempfile.NamedTemporaryFile(delete=False)
            with zipfile.ZipFile(temp_zip.name, 'w') as zipf:
                for root, _, files in os.walk(dataset_dir):
                    for file in files:
                        file_path = os.path.join(root, file)
                        arcname = os.path.relpath(file_path, temp_dir)
                        zipf.write(file_path, arcname)
            
            # Return the zip
            with open(temp_zip.name, 'rb') as f:
                response = HttpResponse(f.read(), content_type='application/zip')
                response['Content-Disposition'] = f'attachment; filename="yolov5_{project.name}.zip"'
                return response
                
    except Exception as e:
        logger.error(f"Export failed: {str(e)}", exc_info=True)
        messages.error(request, f"Export failed: {str(e)}")
        return redirect('labeler:project_detail', pk=project_id)    

class ProjectFromTemplateView(LoginRequiredMixin, CreateView):
    model = Project
    form_class = ProjectForm
    template_name = 'labeler/project_from_template.html'

    def dispatch(self, request, *args, **kwargs):
        # Get template project if provided
        if 'template_pk' in kwargs:
            self.template_project = get_object_or_404(
                Project, 
                pk=kwargs['template_pk'], 
                is_template=True
            )
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Get all template projects to show in the template selection
        context['template_projects'] = Project.objects.filter(is_template=True)
        
        if hasattr(self, 'template_project'):
            # Pre-populate label formset with template's labels
            LabelFormSet = formset_factory(LabelForm, extra=0)
            initial_labels = [
                {'name': label.name, 'color': label.color}
                for label in self.template_project.labels.all()
            ]
            context['label_formset'] = LabelFormSet(
                initial=initial_labels,
                prefix='labels'
            )
            context['is_template_copy'] = True
            context['template_project'] = self.template_project
        return context

    def get_initial(self):
        initial = super().get_initial()
        if hasattr(self, 'template_project'):
            initial.update({
                'name': f"Copy of {self.template_project.name}",
                'description': self.template_project.description
            })
        return initial

    def form_valid(self, form):
        form.instance.owner = self.request.user
        response = super().form_valid(form)
        
        # Copy labels from template if exists
        if hasattr(self, 'template_project'):
            for label in self.template_project.labels.all():
                Label.objects.create(
                    project=self.object,
                    name=label.name,
                    color=label.color
                )
        
        messages.success(
            self.request, 
            f'Project "{self.object.name}" created successfully!'
        )
        return response
# @login_required
# def upload_model(request, pk):
#     """
#     Handle ONNX model file uploads for a project
#     """
#     if request.user.is_superuser:
#         project = get_object_or_404(Project, pk=pk)
#     else:
#         project = get_object_or_404(Project, pk=pk, owner=request.user)
    
#     if request.method == 'POST':
#         form = ModelUploadForm(request.POST, request.FILES)
#         if form.is_valid():
#             try:
#                 # Delete existing model if it exists
#                 if project.onnx_model:
#                     project.onnx_model.delete(save=False)
                
#                 # Save new model
#                 project.onnx_model = request.FILES['onnx_model']
#                 project.save()
                
#                 messages.success(request, "Model uploaded successfully!")
#                 return redirect('labeler:project_detail', pk=project.pk)
                
#             except Exception as e:
#                 messages.error(request, f"Error saving file: {str(e)}")
#         else:
#             for field, errors in form.errors.items():
#                 for error in errors:
#                     messages.error(request, f"{field}: {error}")
#     else:
#         form = ModelUploadForm()
    
#     return render(request, 'labeler/model_upload.html', {
#         'project': project,
#         'form': form,
#         'is_admin': request.user.is_superuser
#     })
@login_required
def upload_model(request, pk):
    """
    Handle ONNX model file uploads for a project
    """
    if request.user.is_superuser:
        project = get_object_or_404(Project, pk=pk)
    else:
        project = get_object_or_404(Project, pk=pk, owner=request.user)
    
    if request.method == 'POST':
        form = ModelUploadForm(request.POST, request.FILES)
        if form.is_valid():
            try:
                # Delete existing model if it exists
                if project.onnx_model:
                    project.onnx_model.delete(save=False)
                
                # Save new model
                project.onnx_model = request.FILES['onnx_model']
                project.save()
                
                messages.success(request, "Model uploaded successfully!")
                return redirect('labeler:project_detail', pk=project.pk)
                
            except Exception as e:
                messages.error(request, f"Error saving file: {str(e)}")
        else:
            for field, errors in form.errors.items():
                for error in errors:
                    messages.error(request, f"{field}: {error}")
    else:
        form = ModelUploadForm()
    
    return render(request, 'labeler/model_upload.html', {
        'project': project,
        'form': form,
        'is_admin': request.user.is_superuser
    })
# ---- add imports at top of file ----


# ---- helper: turn Google Drive share link into a direct-download flow ----
def _extract_gdrive_file_id(url: str) -> str | None:
    pats = [
        r"drive\.google\.com/file/d/([^/]+)/",          # .../file/d/<ID>/view
        r"drive\.google\.com/open\?id=([^&]+)",         # .../open?id=<ID>
        r"drive\.google\.com/uc\?export=download&id=([^&]+)",  # uc?export=download&id=<ID>
    ]
    for p in pats:
        m = re.search(p, url)
        if m:
            return m.group(1)
    return None

def _download_gdrive(session: requests.Session, file_id: str, out_fh) -> tuple[str, int]:
    url = f"https://drive.google.com/uc?export=download&id={file_id}"
    r = session.get(url, stream=True, timeout=120)
    r.raise_for_status()

    # If Google shows a warning page, we need the confirm token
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
            out_fh.write(chunk)
            total += len(chunk)
    return filename, total

def _download_generic(session: requests.Session, url: str, out_fh) -> tuple[str, int]:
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
            out_fh.write(chunk)
            total += len(chunk)
    return filename, total

@login_required
@require_POST
def upload_model_from_url(request, pk):
    """
    Import ONNX model from a remote URL (Google Drive/Dropbox/etc.)
    """
    project = get_object_or_404(Project, pk=pk) if request.user.is_superuser \
              else get_object_or_404(Project, pk=pk, owner=request.user)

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
                # Dropbox: make sure it uses ?dl=1 for direct download
                if "dropbox.com" in url and "dl=1" not in url:
                    url = url.replace("?dl=0", "?dl=1")
                filename, total = _download_generic(s, url, tmp)

        # Replace existing model if present
        if project.onnx_model:
            project.onnx_model.delete(save=False)

        # Save into FileField
        with open(tmp.name, "rb") as fh:
            if not filename.lower().endswith(".onnx"):
                filename += ".onnx"
            project.onnx_model.save(filename, File(fh), save=True)

        messages.success(request, f"Model imported successfully ({total//(1024*1024)} MB).")
        return redirect('labeler:project_detail', pk=project.pk)

    except Exception as e:
        messages.error(request, f"Import failed: {e}")
        return redirect('labeler:project_detail', pk=project.pk)

