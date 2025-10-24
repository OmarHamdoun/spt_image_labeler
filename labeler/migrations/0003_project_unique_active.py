from django.db import migrations, models
from django.db.models import Q


class Migration(migrations.Migration):

    dependencies = [
        ("labeler", "0002_project_is_active"),
    ]

    operations = [
        migrations.AlterUniqueTogether(
            name="project",
            unique_together=set(),
        ),
        migrations.AddConstraint(
            model_name="project",
            constraint=models.UniqueConstraint(
                fields=["name", "owner"],
                condition=Q(is_active=True),
                name="unique_active_project_per_owner",
            ),
        ),
    ]

