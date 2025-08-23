from django.contrib import admin
from django.urls import reverse
from django.utils.html import format_html
from django.http import HttpResponse
from django.core.files.storage import default_storage
from .models import Project, Image, Annotation, Label
import os
import yaml
import zipfile
import tempfile
from django.utils.text import slugify
from PIL import Image as PILImage
from django.contrib.auth import get_user_model
from django import forms

User = get_user_model()

class LabelForm(forms.ModelForm):
    """Custom form for Label with color picker"""
    class Meta:
        model = Label
        fields = '__all__'
        widgets = {
            'color': forms.TextInput(attrs={'type': 'color'}),
        }

class LabelInline(admin.TabularInline):
    """Inline editor for labels within the project admin"""
    model = Label
    form = LabelForm  # Use the custom form with color picker
    extra = 1  # Number of empty forms to show

class ProjectAdmin(admin.ModelAdmin):
    list_display = ('name', 'owner', 'created_at', 'is_template', 'export_yolov5_link')
    list_filter = ('owner', 'is_template')
    search_fields = ('name', 'owner__username')
    readonly_fields = ('created_at', 'updated_at')
    inlines = [LabelInline]  # Add labels inline
    
    def save_model(self, request, obj, form, change):
        """Set owner to current user if not already set"""
        if not obj.owner_id:
            obj.owner = request.user
        super().save_model(request, obj, form, change)
    
    def get_form(self, request, obj=None, **kwargs):
        """Customize form for different scenarios"""
        # Remove the problematic code that tries to access base_fields['owner']
        return super().get_form(request, obj, **kwargs)
    
    def export_yolov5_link(self, obj):
        """Generate export button for project"""
        return format_html(
            '<a class="button" href="{}" style="background-color:#4CAF50;color:white;padding:5px 10px;text-decoration:none;border-radius:3px;">Export YOLOv5 + Images</a>',
            reverse('admin:export_yolov5', args=[obj.id])
        )
    export_yolov5_link.short_description = "Export"
    
    def get_urls(self):
        """Add custom export URL"""
        from django.urls import path
        urls = super().get_urls()
        custom_urls = [
            path('<path:object_id>/export-yolov5/',
                 self.admin_site.admin_view(self.export_yolov5),
                 name='export_yolov5'),
        ]
        return custom_urls + urls
    
    def export_yolov5(self, request, object_id):
        """Export project in YOLOv5 format"""
        project = Project.objects.get(id=object_id)
        
        with tempfile.TemporaryDirectory() as temp_dir:
            base_dir = os.path.join(temp_dir, f"yolov5_{slugify(project.name)}")
            os.makedirs(os.path.join(base_dir, "images"), exist_ok=True)
            os.makedirs(os.path.join(base_dir, "labels"), exist_ok=True)
            
            # Create dataset.yaml
            yaml_content = {
                'path': os.path.abspath(base_dir),
                'train': 'images',
                'val': 'images',
                'nc': project.labels.count(),
                'names': [label.name for label in project.labels.all().order_by('id')]
            }
            
            with open(os.path.join(base_dir, "dataset.yaml"), 'w') as f:
                yaml.dump(yaml_content, f, sort_keys=False)
            
            # Process each image
            for image in project.images.all():
                # 1. Save image
                img_path = os.path.join(base_dir, "images", image.name)
                
                # Handle both FileSystemStorage and default storage
                if hasattr(image.image, 'path'):
                    # Local file system
                    with open(image.image.path, 'rb') as img_file:
                        with open(img_path, 'wb') as dest:
                            dest.write(img_file.read())
                else:
                    # Other storage (S3, etc.)
                    img_content = default_storage.open(image.image.name).read()
                    with open(img_path, 'wb') as dest:
                        dest.write(img_content)
                
                # 2. Create label file
                label_path = os.path.join(base_dir, "labels", 
                                         f"{os.path.splitext(image.name)[0]}.txt")
                
                # Get image dimensions
                with PILImage.open(img_path) as img:
                    img_width, img_height = img.size
                
                with open(label_path, 'w') as f:
                    for ann in image.annotations.all():
                        # Convert to YOLO format
                        x_center = (ann.x + ann.width/2) / img_width
                        y_center = (ann.y + ann.height/2) / img_height
                        width = ann.width / img_width
                        height = ann.height / img_height
                        f.write(f"{ann.label.id} {x_center:.6f} {y_center:.6f} {width:.6f} {height:.6f}\n")
            
            # Create zip
            temp_zip = tempfile.NamedTemporaryFile(delete=False)
            with zipfile.ZipFile(temp_zip.name, 'w', zipfile.ZIP_DEFLATED) as zipf:
                for root, dirs, files in os.walk(base_dir):
                    for file in files:
                        file_path = os.path.join(root, file)
                        arcname = os.path.relpath(file_path, temp_dir)
                        zipf.write(file_path, arcname)
            
            # Return the zip
            with open(temp_zip.name, 'rb') as f:
                response = HttpResponse(f.read(), content_type='application/zip')
                response['Content-Disposition'] = f'attachment; filename="yolov5_{slugify(project.name)}.zip"'
                return response

class LabelAdmin(admin.ModelAdmin):
    form = LabelForm  # Use the custom form with color picker
    list_display = ('name', 'color_preview', 'project')
    list_filter = ('project',)
    search_fields = ('name',)
    
    def color_preview(self, obj):
        """Display a color preview in the list view"""
        if obj.color:
            return format_html(
                '<div style="width: 20px; height: 20px; background-color: {}; border: 1px solid #ccc;"></div>',
                obj.color
            )
        return "-"
    color_preview.short_description = 'Color'

# Register models with their admin classes
admin.site.register(Project, ProjectAdmin)
admin.site.register(Image)
admin.site.register(Annotation)
admin.site.register(Label, LabelAdmin)