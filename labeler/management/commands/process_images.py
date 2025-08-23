from django.core.management.base import BaseCommand
from labeler.models import Image

class Command(BaseCommand):
    help = 'Process images to extract dimensions'
    
    def handle(self, *args, **options):
        images = Image.objects.filter(width=0) | Image.objects.filter(height=0)
        for image in images:
            image.save()  # Will trigger dimension processing
            self.stdout.write(f"Processed {image.file.name}")