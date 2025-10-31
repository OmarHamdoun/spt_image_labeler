from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("labeler", "0002_notification_patient_alter_project_unique_together_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="project",
            name="patient_uuid",
            field=models.CharField(blank=True, max_length=64, null=True, help_text="Stable patient identifier for cross-user copies"),
        ),
    ]
